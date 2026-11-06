"""M7: each kept sentence checked against the messages it cites."""

import numpy as np
import pytest

from memgraph.ground import checks
from memgraph.ground import verify as verify_ground
from memgraph.ground.checks import HIGH, LOW, ground, verdict
from memgraph.ground.evidence import claim_key, claims
from memgraph.narrate.generate import narrate
from memgraph.narrate.prompt import build
from memgraph.retrieve.select import build_selections
from tests.fixtures.fake_embedder import FakeEmbedder
from tests.fixtures.story import ADA, BOB, FAKE, story  # noqa: F401  (story is a fixture)
from tests.test_narrate import FakeLLM, person


@pytest.fixture
def narrated(story):
    build_selections(story, model_id=FAKE)
    narrate(story, FakeLLM())
    return story


class Scripted:
    """An embedder whose sentence-to-sources cosine is whatever the test says.

    `cosines` maps a sentence's text to the similarity it should get with its
    evidence; every other text gets an unrelated direction."""
    model_id = "scripted@test"

    def __init__(self, conn, cosines: dict[str, float]):
        self.pairs = {}
        for c in claims(conn):
            self.pairs[c.evidence] = cosines.get(c.text, 0.0)
        self.cosines = cosines

    def encode(self, texts):
        out = np.zeros((len(texts), 3), dtype=np.float32)
        for i, text in enumerate(texts):
            if text in self.cosines:                 # a sentence: the first axis
                out[i] = [1, 0, 0]
            else:                                    # its sources, at the scripted angle
                cos = self.pairs.get(text, 0.0)
                out[i] = [cos, np.sqrt(max(0.0, 1 - cos * cos)), 0]
        return out


FIRST = "You and them talked about dinner plans downtown."
SECOND = "You made plans for the weekend."


# --- what a sentence is checked against -------------------------------------------------

@pytest.mark.parametrize("named", [False, True])
def test_each_cited_message_is_rendered_exactly_as_the_prompt_showed_it(narrated, named):
    if named:       # their name, not "them", once Contacts knows it
        narrated.execute("UPDATE persons SET name = 'Ada Lovelace' WHERE id = ?",
                         (person(narrated, ADA),))
    # A long message is cut, a multi-line one flattened, as the prompt shows them.
    narrated.execute("UPDATE messages SET text = ? WHERE id = (SELECT message_id FROM"
                     " narration_messages WHERE number = 1 LIMIT 1)",
                     ("dinner plans\n" + "word " * 120,))
    found = claims(narrated)
    assert any("Ada Lovelace" in c.evidence for c in found) == named
    assert any(x.text.endswith("…") for c in found for x in c.cited)
    assert len(found) == 4
    for c in found:
        prompt = build(narrated, c.person_id, c.chat_kind).user
        for cited in c.cited:
            assert f"[{cited.number}] {cited.speaker}: {cited.text}" in prompt.splitlines()
        assert c.evidence == "\n".join(f"{x.speaker}: {x.text}" for x in c.cited)


def test_the_numbers_cited_are_the_ones_the_sentence_wrote(narrated):
    by = {(c.person_id, c.text): [x.number for x in c.cited] for c in claims(narrated)}
    ada = person(narrated, ADA)
    assert by[(ada, FIRST)] == [1, 2] and by[(ada, SECOND)] == [3]


def test_the_key_is_the_sentence_and_the_sources_own_ids_in_any_order():
    a = claim_key("You met. ", [("imessage_mac", "7"), ("imessage_mac", "9")])
    assert a == claim_key("You met. ", [("imessage_mac", "9"), ("imessage_mac", "7")])
    assert a != claim_key("You met.", [("imessage_mac", "7"), ("imessage_mac", "9")])
    assert a != claim_key("You met. ", [("imessage_mac", "7"), ("imessage_mac", "8")])
    assert a != claim_key("You met. ", [("whatsapp", "7"), ("imessage_mac", "9")])


def test_the_key_survives_message_ids_being_handed_out_again(narrated):
    """`ingest` renumbers every message; the owner's labels must not notice."""
    before = {(c.person_id, c.chat_kind, c.position): c.key for c in claims(narrated)}
    narrated.execute("PRAGMA foreign_keys = OFF")
    narrated.execute("PRAGMA defer_foreign_keys = ON")
    for table, column in (("narration_messages", "message_id"), ("window_messages", "message_id")):
        narrated.execute(f"UPDATE {table} SET {column} = {column} + 100000")
    narrated.execute("UPDATE messages SET id = id + 100000")
    narrated.execute("""UPDATE claims SET cited_message_ids = (
        SELECT json_group_array(j.value + 100000) FROM json_each(claims.cited_message_ids) j)""")
    after = {(c.person_id, c.chat_kind, c.position): c.key for c in claims(narrated)}
    assert after == before


# --- tier 1 --------------------------------------------------------------------------

@pytest.mark.parametrize("similarity, judge, expected", [
    (LOW - 0.01, "yes", ("unsupported", 1)),     # far apart: no judge overrides it
    (LOW, None, ("undecided", 2)),               # LOW itself is in the middle
    (HIGH - 0.01, None, ("undecided", 2)),
    (HIGH, "no", ("supported", 1)),              # HIGH itself decides alone
    (0.45, "yes", ("supported", 2)),
    (0.45, "no", ("unsupported", 2)),
    (0.45, "unparsed", ("undecided", 2)),
])
def test_only_the_ends_of_the_scale_decide_on_their_own(similarity, judge, expected):
    assert verdict(similarity, judge, LOW, HIGH) == expected


def test_every_sentence_gets_a_check_with_the_verdict_its_similarity_gives(narrated):
    scripted = Scripted(narrated, {FIRST: 0.9, SECOND: 0.1})
    r = ground(narrated, scripted)
    rows = narrated.execute(
        "SELECT c.text, k.similarity, k.verdict, k.tier, k.judge FROM claim_checks k"
        " JOIN claims c USING (person_id, chat_kind, position)").fetchall()
    assert len(rows) == 4
    for text, similarity, called, tier, judge in rows:
        assert judge is None and tier == 1
        assert (similarity, called) == ((pytest.approx(0.9, abs=1e-5), "supported") if text == FIRST
                                        else (pytest.approx(0.1, abs=1e-5), "unsupported"))
    assert (r["tier1_supported"], r["tier1_unsupported"], r["undecided"]) == (2, 2, 0)


def test_the_middle_stays_undecided_without_a_judge(narrated):
    r = ground(narrated, Scripted(narrated, {FIRST: 0.45, SECOND: 0.45}))
    assert r["undecided"] == 4 and r["tier1_supported"] == r["tier1_unsupported"] == 0
    assert "tier 2 not asked" in checks.format_report(r)


def test_the_run_records_the_thresholds_and_model_every_verdict_came_from(narrated):
    ground(narrated, Scripted(narrated, {FIRST: 0.5, SECOND: 0.5}), low=0.4, high=0.45)
    assert [tuple(r) for r in narrated.execute(
        "SELECT embedder, low, high, calibrated, claims FROM ground_runs")] == [
        ("scripted@test", 0.4, 0.45, 0, 4)]
    assert {v for (v,) in narrated.execute("SELECT verdict FROM claim_checks")} == {"supported"}


def test_a_rerun_replaces_every_check_and_the_run(narrated):
    ground(narrated, Scripted(narrated, {FIRST: 0.9, SECOND: 0.9}))
    ground(narrated, Scripted(narrated, {FIRST: 0.1, SECOND: 0.1}))
    assert narrated.execute("SELECT count(*) FROM ground_runs").fetchone()[0] == 1
    assert {v for (v,) in narrated.execute("SELECT verdict FROM claim_checks")} == {"unsupported"}


def test_the_real_shape_of_the_embedder_is_used(narrated):
    """With the bag-of-words stand-in, the sentence about dinner plans downtown
    sits nearer its sources than the one about the weekend does to its own."""
    ground(narrated, FakeEmbedder())
    score = dict(narrated.execute(
        "SELECT c.text, k.similarity FROM claim_checks k JOIN claims c"
        " USING (person_id, chat_kind, position) WHERE k.person_id = ?",
        (person(narrated, ADA),)).fetchall())
    assert score[FIRST] > score[SECOND]


def test_the_report_says_the_thresholds_are_provisional(narrated):
    text = checks.format_report(ground(narrated, FakeEmbedder()))
    assert "PROVISIONAL" in text and "no rate above is a measurement" in text


def test_nothing_to_check_is_said_plainly(story):
    build_selections(story, model_id=FAKE)
    narrate(story, FakeLLM(["You grew close."] * 6))       # nothing citable: nothing kept
    assert "kept none yet" in checks.format_report(ground(story, FakeEmbedder()))


# --- the checks go with their sentences ------------------------------------------------

def test_asking_again_takes_the_old_checks_with_the_old_sentences(narrated):
    ground(narrated, FakeEmbedder())

    class Newer(FakeLLM):
        model_id = "fake-llm@newer"

    narrate(narrated, Newer())                    # replaces every claim: must not fail
    assert narrated.execute("SELECT count(*) FROM claim_checks").fetchone()[0] == 0
    found = {f.name: f for f in verify_ground.run_checks(narrated)}
    assert not found["every sentence kept has been checked"].ok
    assert found["every sentence kept has been checked"].advisory


def test_rebuilding_people_drops_the_checks(narrated):
    from memgraph.derived import DERIVED_OBJECTS

    ground(narrated, FakeEmbedder())
    for kind, name in DERIVED_OBJECTS:
        narrated.execute(f"DROP {kind.upper()} IF EXISTS {name}")
    assert not narrated.execute(
        "SELECT 1 FROM sqlite_master WHERE name IN ('claim_checks', 'ground_runs')").fetchone()


# --- verify ------------------------------------------------------------------------------

def failed(conn):
    return {f.name for f in verify_ground.run_checks(conn) if not f.ok and not f.advisory}


def test_a_fresh_check_passes_every_invariant(narrated):
    ground(narrated, FakeEmbedder())
    assert all(f.ok for f in verify_ground.run_checks(narrated))


def test_a_verdict_its_inputs_do_not_give_fails(narrated):
    ground(narrated, Scripted(narrated, {FIRST: 0.9, SECOND: 0.9}))
    narrated.execute("UPDATE claim_checks SET verdict = 'unsupported' WHERE rowid = 1")
    assert failed(narrated) == {"every verdict follows from its similarity, judge and thresholds"}


def test_a_check_of_a_sentence_since_rewritten_fails(narrated):
    ground(narrated, FakeEmbedder())
    narrated.execute("UPDATE claims SET text = 'You and them never spoke.' WHERE position = 0")
    assert failed(narrated) == {"every check is of the sentence and sources as they now are"}


def test_a_verdict_credited_to_the_wrong_tier_fails(narrated):
    ground(narrated, Scripted(narrated, {FIRST: 0.9, SECOND: 0.9}))
    narrated.execute("UPDATE claim_checks SET tier = 2 WHERE rowid = 1")
    assert failed(narrated) == {"every verdict follows from its similarity, judge and thresholds"}


def test_a_second_run_record_fails(narrated):
    ground(narrated, FakeEmbedder())
    narrated.execute("INSERT INTO ground_runs SELECT * FROM ground_runs")
    assert failed(narrated) == {"one run recorded, and no check it did not make"}


def test_a_check_no_run_made_fails(narrated):
    ground(narrated, FakeEmbedder())
    narrated.execute("UPDATE ground_runs SET claims = claims - 1")
    assert failed(narrated) == {"one run recorded, and no check it did not make"}


def test_before_any_check_verify_says_what_to_run(narrated):
    (only,) = verify_ground.run_checks(narrated)
    assert only.advisory and "memgraph ground" in only.fix


# --- the command --------------------------------------------------------------------------

def test_ground_prints_counts_and_never_what_was_written(story, tmp_path, monkeypatch, capsys):
    import memgraph.db
    import memgraph.retrieve.embed as embed
    from memgraph.__main__ import main

    build_selections(story, model_id=FAKE)
    narrate(story, FakeLLM(["You and them discussed the secretword plan. [1]"] * 4))
    story.commit()
    monkeypatch.setattr(embed, "Embedder", FakeEmbedder)
    monkeypatch.setattr(memgraph.db, "MEMORY_DB", tmp_path / "memory.db")
    assert main(["ground"]) == 0
    out = capsys.readouterr()
    assert "sentences checked" in out.out and "every verdict follows" in out.out
    assert "secretword" not in out.out + out.err and "dinner" not in out.out + out.err
    assert main(["verify"]) in (0, 1)
    assert "Groundedness (M7):" in capsys.readouterr().out


def test_ground_before_narrate_names_the_step(story, tmp_path, monkeypatch, capsys):
    import memgraph.db
    from memgraph.__main__ import main

    build_selections(story, model_id=FAKE)
    story.execute("CREATE TABLE nodes (id INTEGER)")    # the story skips M3; everything else ran
    story.commit()
    monkeypatch.setattr(memgraph.db, "MEMORY_DB", tmp_path / "memory.db")
    assert main(["ground"]) == 1
    assert "memgraph narrate" in capsys.readouterr().err
