"""M7: each kept sentence checked against the messages it cites."""

import itertools
import json

import numpy as np
import pytest

from conscience.ground import checks
from conscience.ground import verify as verify_ground
from conscience.ground.checks import LOW, ground, verdict
from conscience.ground import judge as judges
from conscience.ground.evidence import claim_key, claims
from conscience.narrate import llm
from conscience.narrate.llm import Reply
from conscience.narrate.generate import narrate
from conscience.narrate.prompt import build
from conscience.retrieve.select import build_selections
from tests.fixtures.fake_embedder import FakeEmbedder
from tests.fixtures.story import ADA, BOB, FAKE, story  # noqa: F401  (story is a fixture)
from tests.test_narrate import FakeLLM, person, stand_in  # noqa: F401  (a fixture)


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
    narrate(narrated, FakeLLM())                    # the prompts changed: narrated again
    found = claims(narrated)
    assert any("Ada Lovelace" in c.evidence for c in found) == named
    assert any(x.text.endswith("…") for c in found for x in c.cited)
    assert len(found) == 4 and all(c.current for c in found)
    for c in found:
        prompt = build(narrated, c.person_id, c.chat_kind).user
        for cited in c.cited:
            assert f"[{cited.number}] {cited.speaker}: {cited.text}" in prompt.splitlines()
        assert c.evidence == "\n".join(f"{x.speaker}: {x.text}" for x in c.cited)


@pytest.mark.parametrize("change", ["text", "name"])
def test_a_source_changed_after_narration_leaves_what_was_shown(narrated, change):
    """The evidence is what the narrator saw, kept when it was asked: an edit or
    a rename afterwards does not rewrite it, and the claim is no longer current
    until it is narrated again."""
    before = {c.key: c.shown() for c in claims(narrated)}
    if change == "text":
        narrated.execute("UPDATE messages SET text = 'edited after the fact' WHERE id ="
                         " (SELECT message_id FROM narration_messages WHERE number = 1 LIMIT 1)")
    else:
        narrated.execute("UPDATE persons SET name = 'Ada Lovelace' WHERE id = ?",
                         (person(narrated, ADA),))
    found = claims(narrated)
    assert {c.key: c.shown() for c in found} == before
    assert not all(c.current for c in found)
    narrate(narrated, FakeLLM())
    assert all(c.current for c in claims(narrated))


def test_a_rebuilt_window_does_not_redate_what_was_shown(narrated):
    """M5 can re-cut its windows, and with them the heading over a message:
    the date the prompt showed stays the one it showed."""
    before = {c.key: c.shown() for c in claims(narrated)}
    narrated.execute("UPDATE windows SET first_ts = first_ts - 40 * 86400")
    assert {c.key: c.shown() for c in claims(narrated)} == before


def test_a_narration_from_before_the_lines_were_kept_is_rebuilt_then_filled_in(narrated):
    """An older database has no shown lines: its claims read as they always
    did, and the next narrate that finds the prompt unchanged fills them in
    without asking the model again."""
    before = {c.key: c.shown() for c in claims(narrated)}
    narrated.execute("UPDATE narration_messages SET speaker = NULL, text = NULL, day = NULL")
    assert {c.key: c.shown() for c in claims(narrated)} == before
    llm = FakeLLM()
    narrate(narrated, llm)
    assert llm.calls == []
    assert narrated.execute("SELECT count(*) FROM narration_messages WHERE text IS NULL"
                            ).fetchone()[0] == 0
    assert {c.key: c.shown() for c in claims(narrated)} == before


def test_an_older_table_gains_the_shown_columns(story):
    """narration_messages made before the columns existed gets them, empty."""
    story.execute("""CREATE TABLE narration_messages (person_id INTEGER NOT NULL,
        chat_kind TEXT NOT NULL, number INTEGER NOT NULL, message_id INTEGER NOT NULL,
        PRIMARY KEY (person_id, chat_kind, number))""")
    build_selections(story, model_id=FAKE)
    narrate(story, FakeLLM())
    columns = {r[1] for r in story.execute("PRAGMA table_info(narration_messages)")}
    assert {"speaker", "text", "day"} <= columns
    assert len(claims(story)) == 4


def test_claims_are_read_in_a_few_queries_not_per_citation(narrated):
    statements = []
    narrated.set_trace_callback(statements.append)
    found = claims(narrated)
    narrated.set_trace_callback(None)
    assert sum(len(c.cited) for c in found) > 4
    assert len(statements) <= 4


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
    (LOW, None, ("undecided", 2)),               # LOW itself goes to the judge
    (0.99, None, ("undecided", 2)),              # however close, similarity never accepts
    (0.99, "no", ("unsupported", 2)),            # the judge decides even near 1
    (0.45, "yes", ("supported", 2)),
    (0.45, "no", ("unsupported", 2)),
    (0.45, "unparsed", ("undecided", 2)),
])
def test_similarity_only_rejects_and_the_judge_decides_the_rest(similarity, judge, expected):
    assert verdict(similarity, judge, LOW) == expected


def test_every_sentence_gets_a_check_with_the_verdict_its_similarity_gives(narrated):
    scripted = Scripted(narrated, {FIRST: 0.9, SECOND: 0.1})
    r = ground(narrated, scripted)
    rows = narrated.execute(
        "SELECT c.text, k.similarity, k.verdict, k.tier, k.judge FROM claim_checks k"
        " JOIN claims c USING (person_id, chat_kind, position)").fetchall()
    assert len(rows) == 4
    for text, similarity, called, tier, judge in rows:
        assert judge is None
        assert (similarity, called, tier) == (
            (pytest.approx(0.9, abs=1e-5), "undecided", 2) if text == FIRST
            else (pytest.approx(0.1, abs=1e-5), "unsupported", 1))
    assert (r["tier1_unsupported"], r["undecided"]) == (2, 2)


def test_the_middle_stays_undecided_without_a_judge(narrated):
    r = ground(narrated, Scripted(narrated, {FIRST: 0.45, SECOND: 0.45}))
    assert r["undecided"] == 4 and r["tier1_unsupported"] == 0
    assert "tier 2 not asked" in checks.format_report(r)


def test_the_run_records_the_thresholds_and_model_every_verdict_came_from(narrated):
    ground(narrated, Scripted(narrated, {FIRST: 0.5, SECOND: 0.5}), FakeJudge(default="yes"),
           low=0.4)
    assert [tuple(r) for r in narrated.execute(
        "SELECT embedder, low, calibrated, claims FROM ground_runs")] == [
        ("scripted@test", 0.4, 0, 4)]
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
    from conscience.derived import DERIVED_OBJECTS

    ground(narrated, FakeEmbedder())
    for kind, name in DERIVED_OBJECTS:
        narrated.execute(f"DROP {kind.upper()} IF EXISTS {name}")
    assert not narrated.execute(
        "SELECT 1 FROM sqlite_master WHERE name IN ('claim_checks', 'ground_runs')").fetchone()


# --- verify ------------------------------------------------------------------------------

def failed(conn):
    return {f.name for f in verify_ground.run_checks(conn) if not f.ok and not f.advisory}


def unlabelled_only(conn):
    """Nothing open but the review asking for the owner's labels."""
    return {f.name for f in verify_ground.run_checks(conn) if not f.ok} == {
        "enough of your labels to calibrate the verifier"}


def test_a_fresh_check_passes_every_invariant(narrated):
    ground(narrated, FakeEmbedder())
    assert not failed(narrated) and unlabelled_only(narrated)


def test_a_verdict_its_inputs_do_not_give_fails(narrated):
    ground(narrated, Scripted(narrated, {FIRST: 0.9, SECOND: 0.9}))
    narrated.execute("UPDATE claim_checks SET verdict = 'unsupported' WHERE rowid = 1")
    assert failed(narrated) == {"every verdict follows from its similarity, judge and cut"}


def test_a_check_of_a_sentence_since_rewritten_fails(narrated):
    ground(narrated, FakeEmbedder())
    narrated.execute("UPDATE claims SET text = 'You and them never spoke.' WHERE position = 0")
    assert failed(narrated) == {"every check is of the sentence and sources as they now are"}


def test_a_verdict_credited_to_the_wrong_tier_fails(narrated):
    # Under LOW, similarity decides alone: tier 1. (Once 0.9 was tier 1 too, but
    # since the judge decides everything above LOW, 0.9 is already tier 2 and
    # crediting it there changed nothing — the check was never tested.)
    ground(narrated, Scripted(narrated, {FIRST: LOW - 0.2, SECOND: LOW - 0.2}))
    assert narrated.execute("SELECT tier FROM claim_checks WHERE rowid = 1").fetchone()[0] == 1
    narrated.execute("UPDATE claim_checks SET tier = 2 WHERE rowid = 1")
    assert failed(narrated) == {"every verdict follows from its similarity, judge and cut"}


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
    assert only.advisory and "conscience ground" in only.fix


# --- the command --------------------------------------------------------------------------

def test_ground_prints_counts_and_never_what_was_written(story, tmp_path, monkeypatch, capsys):
    import conscience.db
    import conscience.retrieve.embed as embed
    from conscience.__main__ import main

    build_selections(story, model_id=FAKE)
    narrate(story, FakeLLM(["You and them discussed the secretword plan. [1]"] * 4))
    story.commit()
    monkeypatch.setattr(embed, "Embedder", FakeEmbedder)
    monkeypatch.setattr(llm, "HOST", f"http://127.0.0.1:{closed_port()}")   # never a real model
    monkeypatch.setattr(conscience.db, "MEMORY_DB", tmp_path / "memory.db")
    assert main(["ground"]) == 0
    out = capsys.readouterr()
    assert "sentences checked" in out.out and "every verdict follows" in out.out
    assert "tier 2 not asked" in out.err and "brew install ollama" in out.err
    assert "secretword" not in out.out + out.err and "dinner" not in out.out + out.err
    assert main(["verify"]) in (0, 1)
    assert "Groundedness (M7):" in capsys.readouterr().out


def test_ground_require_model_fails_without_it_and_checks_nothing(story, tmp_path, monkeypatch,
                                                                  capsys):
    """The recorded demo asks for this: similarity alone must not pass for a
    model-backed check, so a missing model stops ground before it checks."""
    import conscience.db
    import conscience.retrieve.embed as embed
    from conscience.__main__ import main

    build_selections(story, model_id=FAKE)
    narrate(story, FakeLLM(["You and them discussed the secretword plan. [1]"] * 4))
    story.commit()
    monkeypatch.setattr(embed, "Embedder", FakeEmbedder)
    monkeypatch.setattr(llm, "HOST", f"http://127.0.0.1:{closed_port()}")   # no model here
    monkeypatch.setattr(conscience.db, "MEMORY_DB", tmp_path / "memory.db")
    assert main(["ground", "--require-model"]) == 1
    out = capsys.readouterr()
    assert "sentences checked" not in out.out and "tier 2 not asked" not in out.err
    assert "brew install ollama" in out.err
    assert story.execute("SELECT name FROM sqlite_master WHERE name = 'claim_checks'"
                         ).fetchone() is None


def test_ground_before_narrate_names_the_step(story, tmp_path, monkeypatch, capsys):
    import conscience.db
    from conscience.__main__ import main

    build_selections(story, model_id=FAKE)
    story.execute("CREATE TABLE nodes (id INTEGER)")    # the story skips M3; everything else ran
    story.commit()
    monkeypatch.setattr(conscience.db, "MEMORY_DB", tmp_path / "memory.db")
    assert main(["ground"]) == 1
    assert "conscience narrate" in capsys.readouterr().err


def closed_port() -> int:
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# --- tier 2: the judge -------------------------------------------------------------------

class FakeJudge:
    """Scripted yes/no answers, by statement; records every question. Never a real model."""
    model_id = "fake-judge@test"

    def __init__(self, answers=None, default="yes"):
        self.answers = answers or {}
        self.default = default
        self.asked: list[tuple[str, str, int]] = []
        self.options: list[dict] = []          # think / num_predict, when a trial sets them

    def generate(self, system, user, *, seed, **options):
        self.asked.append((system, user, seed))
        self.options.append(options)
        statement = user.split("Statement: ", 1)[1].split("\n", 1)[0]
        return Reply(self.answers.get(statement, self.default), "stop", 80, 1, 0.01)


@pytest.mark.parametrize("reply, answer", [
    ("yes", "yes"), ("No", "no"), (" YES. ", "yes"), ("no!", "no"), ('"yes"', "yes"),
    ("**No**", "no"),
    ("Yes, they planned dinner.", "unparsed"),      # an answer and a reason: not one word
    ("maybe", "unparsed"), ("", "unparsed"), ("yes no", "unparsed"), ("nope", "unparsed"),
])
def test_only_a_plain_yes_or_no_is_an_answer(reply, answer):
    assert judges.parse_answer(reply) == answer


def test_the_question_cannot_change_without_a_new_version():
    assert judges.wording_hash() == judges.VERSIONS[judges.JUDGE_VERSION]
    assert len(set(judges.VERSIONS.values())) == len(judges.VERSIONS)


def test_the_judge_is_shown_the_sentence_and_only_its_cited_messages(narrated):
    for c in claims(narrated):
        q = judges.question(c)
        prompt = build(narrated, c.person_id, c.chat_kind).user.splitlines()
        shown = [line for line in q.splitlines() if line.startswith("[")]
        assert shown == [f"[{x.number}] {x.speaker}: {x.text}" for x in c.cited]
        assert all(line in prompt for line in shown)
        assert f"Statement: {c.text}" in q


def test_the_judge_decides_everything_similarity_does_not_reject(narrated):
    """High similarity is no defence: an on-topic sentence can still be false."""
    scripted = Scripted(narrated, {FIRST: 0.9, SECOND: 0.1})
    fake = FakeJudge({FIRST: "no", SECOND: "yes"})
    r = ground(narrated, scripted, fake)
    called = dict(narrated.execute(
        "SELECT c.text || '/' || k.tier, k.verdict FROM claim_checks k JOIN claims c"
        " USING (person_id, chat_kind, position)").fetchall())
    assert called == {f"{FIRST}/2": "unsupported", f"{SECOND}/1": "unsupported"}
    assert len(fake.asked) == 4                     # every sentence, so the cut can move
    assert all(seed == judges.SEED for _, _, seed in fake.asked)
    assert (r["tier2_unsupported"], r["tier1_unsupported"], r["asked"]) == (2, 2, 4)


def test_an_unparsed_answer_leaves_the_sentence_undecided(narrated):
    r = ground(narrated, Scripted(narrated, {FIRST: 0.45, SECOND: 0.45}),
               FakeJudge(default="Probably yes."))
    assert r["undecided"] == 4
    assert {j for (j,) in narrated.execute("SELECT judge FROM claim_checks")} == {"unparsed"}
    assert "not yes or no" in checks.format_report(r)


def test_the_run_names_the_judge_and_its_question(narrated):
    ground(narrated, FakeEmbedder(), FakeJudge())
    assert tuple(narrated.execute("SELECT judge_model, judge_version FROM ground_runs"
                                  ).fetchone()) == ("fake-judge@test", judges.JUDGE_VERSION)


def test_a_second_run_asks_the_judge_nothing(narrated):
    ground(narrated, FakeEmbedder(), FakeJudge())
    again = FakeJudge()
    r = ground(narrated, FakeEmbedder(), again)
    assert again.asked == [] and (r["asked"], r["reused"]) == (0, 4)
    assert "asked 0 now, 4 answers reused" in checks.format_report(r)


def test_another_model_or_question_is_asked_everything_again(narrated, monkeypatch):
    ground(narrated, FakeEmbedder(), FakeJudge())

    class Other(FakeJudge):
        model_id = "fake-judge@other"

    other = Other()
    ground(narrated, FakeEmbedder(), other)
    assert len(other.asked) == 4
    monkeypatch.setattr(judges, "CURRENT", judges.Question("judge-test", judges.SYSTEM,
                                                         judges.USER))
    reworded = FakeJudge()
    ground(narrated, FakeEmbedder(), reworded)
    assert len(reworded.asked) == 4


def test_a_changed_source_is_asked_about_again_and_only_there(narrated):
    ground(narrated, FakeEmbedder(), FakeJudge())
    narrated.execute("UPDATE messages SET text = 'edited after the fact' WHERE id ="
                     " (SELECT message_id FROM narration_messages WHERE number = 3 LIMIT 1)")
    unchanged = FakeJudge()             # until it is narrated again, it was shown the old text
    ground(narrated, FakeEmbedder(), unchanged)
    assert unchanged.asked == []
    narrate(narrated, FakeLLM())
    again = FakeJudge()
    ground(narrated, FakeEmbedder(), again)
    assert [u.split("Statement: ")[1].splitlines()[0] for _, u, _ in again.asked] == [SECOND]


def test_answers_survive_a_rebuild_and_go_when_their_sentence_does(narrated):
    """Kept across M1/M2 like the embedding cache — but nothing about a sentence outlives it."""
    import re

    from conscience.derived import DERIVED_OBJECTS

    created = {re.match(r"\s*CREATE TABLE IF NOT EXISTS (\w+)", stmt).group(1)
               for stmt in judges.JUDGE_SCHEMA}
    assert created == set(judges.PERSISTENT)
    assert not created & {name for _, name in DERIVED_OBJECTS}

    ground(narrated, FakeEmbedder(), FakeJudge())
    narrate(narrated, type("Newer", (FakeLLM,), {"model_id": "fake-llm@newer"})(
        ["You and them made dinner plans. [1]"] * 8))
    r = ground(narrated, FakeEmbedder(), FakeJudge())
    assert narrated.execute("SELECT count(*) FROM judgements").fetchone()[0] == 2
    assert r["asked"] == 2


def test_a_tampered_answer_fails(narrated):
    ground(narrated, FakeEmbedder(), FakeJudge())
    narrated.execute("UPDATE claim_checks SET judge = 'no' WHERE rowid = 1")
    assert "every judge's answer is the one it gave" in failed(narrated)


def test_an_answer_with_no_judge_behind_it_fails(narrated):
    ground(narrated, FakeEmbedder())
    narrated.execute("UPDATE claim_checks SET judge = 'yes' WHERE rowid = 1")
    assert "every judge's answer is the one it gave" in failed(narrated)


def test_a_fresh_judged_run_passes_every_invariant(narrated):
    ground(narrated, FakeEmbedder(), FakeJudge({FIRST: "no"}))
    assert not failed(narrated) and unlabelled_only(narrated)


def test_ground_with_the_judge_prints_counts_only(story, tmp_path, monkeypatch, capsys):
    import conscience.db
    import conscience.retrieve.embed as embed
    from conscience.__main__ import main

    build_selections(story, model_id=FAKE)
    narrate(story, FakeLLM(["You and them discussed the secretword plan. [1]"] * 4))
    story.commit()
    monkeypatch.setattr(embed, "Embedder", FakeEmbedder)
    monkeypatch.setattr(llm, "Ollama", lambda: FakeJudge())
    monkeypatch.setattr(conscience.db, "MEMORY_DB", tmp_path / "memory.db")
    assert main(["ground"]) == 0
    out = capsys.readouterr()
    assert "tier 2: supported" in out.out and "fake-judge@test" in out.out
    assert "every judge's answer is the one it gave: all of them" in out.out
    assert "secretword" not in out.out + out.err and "dinner" not in out.out + out.err


def test_ground_refuses_a_server_not_confirmed_private_and_records_nothing(
        story, stand_in, tmp_path, monkeypatch, capsys):
    """Without the model, ground falls back to similarity alone. A server that
    answers but is not confirmed private is not that: it stops, and says why."""
    import conscience.db
    import conscience.retrieve.embed as embed
    from conscience.__main__ import main
    from tests.test_narrate import _Ollama

    build_selections(story, model_id=FAKE)
    narrate(story, FakeLLM(["You and them discussed the plan. [1]"] * 4))
    story.commit()
    monkeypatch.setattr(embed, "Embedder", FakeEmbedder)
    monkeypatch.setattr(llm, "HOST", stand_in)
    monkeypatch.setattr(conscience.db, "MEMORY_DB", tmp_path / "memory.db")
    assert main(["ground"]) == 1
    assert "refusing the local model server" in capsys.readouterr().err
    assert _Ollama.chats == []
    runs = story.execute("SELECT 1 FROM sqlite_master WHERE name = 'ground_runs'").fetchone()
    assert not runs or not story.execute("SELECT 1 FROM ground_runs").fetchone()


# --- M7.3: the owner's labels ---------------------------------------------------------------

from conscience.ground import gold  # noqa: E402


def label(conn, answers, **kw):
    import io

    out = io.StringIO()
    feed = iter(answers)

    def read(prompt):
        out.write(prompt)
        try:
            return next(feed)
        except StopIteration:
            raise EOFError from None

    added = gold.session(conn, read=read, out=out, **kw)
    return added, out.getvalue()


def forget_labels(conn):
    conn.execute("DELETE FROM gold_labels")
    conn.execute("DELETE FROM gold_answers")


def stored(conn):
    keys = {c.key: c.text for c in claims(conn)}
    return sorted((keys[k], v) for k, v in conn.execute("SELECT claim_key, label FROM gold_labels"))


def test_yes_and_no_are_stored_skip_is_not_and_quit_keeps_everything(narrated):
    order = [c.text for c in gold.order(claims(narrated))]
    added, out = label(narrated, ["y", "s", "n", "q"])
    assert added == 2
    assert stored(narrated) == sorted([(order[0], "supported"), (order[2], "unsupported")])
    assert "2 labelled now; 2 of 4 sentences labelled in all." in out
    assert "M7 needs 50" in out


def test_the_session_asks_the_verifiers_question_and_shows_what_the_judge_saw(narrated):
    _, out = label(narrated, ["q"])
    first = gold.order(claims(narrated))[0]
    assert "do the messages under it show" in out and 'is a "no"' in out
    assert f"  {first.text}" in out
    for c in first.cited:
        assert f"    [{c.number}] {c.speaker}: {c.text}" in out


def test_labelling_is_blind_to_the_verifier(narrated):
    ground(narrated, Scripted(narrated, {FIRST: 0.45, SECOND: 0.9}), FakeJudge({FIRST: "no"}))
    _, out = label(narrated, ["s", "s", "s", "s"])
    for hint in ("supported", "similarity", "0.45", "0.9", "judge", "tier"):
        assert hint not in out.lower()


def test_a_second_session_picks_up_where_the_first_stopped(narrated):
    label(narrated, ["y", "q"])
    added, out = label(narrated, ["n", "n", "n"])
    assert added == 3 and len(stored(narrated)) == 4
    assert "— 2 of 4 —" in out
    assert label(narrated, [])[1].startswith("Every one of the 4 sentences is labelled.")


def test_undo_takes_back_the_last_label_and_asks_it_again(narrated):
    order = [c.text for c in gold.order(claims(narrated))]
    added, out = label(narrated, ["y", "y", "u", "n", "q"])
    assert "(last label undone)" in out
    assert stored(narrated) == sorted([(order[0], "supported"), (order[1], "unsupported")])
    assert added == 2


def test_undo_with_nothing_this_session_changes_nothing(narrated):
    label(narrated, ["y", "q"])
    _, out = label(narrated, ["u", "q"])
    assert "(nothing to undo this session)" in out and len(stored(narrated)) == 1


def test_anything_else_is_asked_again(narrated):
    added, out = label(narrated, ["yes please", "maybe", "Y", "q"])
    assert out.count("Type y, n, s, u or q.") == 2 and added == 1


def test_running_out_of_input_saves_what_was_given(narrated):
    added, _ = label(narrated, ["n"])
    assert added == 1 and len(stored(narrated)) == 1


def test_a_limit_stops_the_session(narrated):
    added, _ = label(narrated, ["y"] * 4, limit=2)
    assert added == 2


def test_one_sentence_and_its_sources_in_two_narrations_is_asked_once(narrated):
    first = claims(narrated)[0]
    narrated.execute("PRAGMA foreign_keys = OFF")
    narrated.execute("UPDATE claims SET text = ?, cited_message_ids = ? WHERE person_id = ?"
                     " AND position = 1", (first.text, json.dumps(
                         json.loads(narrated.execute(
                             "SELECT cited_message_ids FROM claims WHERE person_id = ? AND"
                             " position = 0", (first.person_id,)).fetchone()[0])),
                         first.person_id))
    keys = [c.key for c in claims(narrated)]
    assert len(set(keys)) == 3
    added, _ = label(narrated, ["y"] * 4)
    assert added == 3


def test_labels_survive_every_rebuild_and_wait_for_their_sentence(narrated):
    import re

    from conscience.derived import DERIVED_OBJECTS

    created = {re.match(r"\s*CREATE TABLE IF NOT EXISTS (\w+)", stmt).group(1)
               for stmt in gold.GOLD_SCHEMA}
    assert created == set(gold.PERSISTENT)
    assert not created & {name for _, name in DERIVED_OBJECTS}

    label(narrated, ["y", "y", "n", "n"])
    narrate(narrated, type("Newer", (FakeLLM,), {"model_id": "fake-llm@newer"})(
        ["You and them made dinner plans. [1]"] * 8))
    assert gold.counts(narrated) == {"labelled": 0, "supported": 0, "unsupported": 0,
                                   "review": 0, "waiting": 4}
    narrate(narrated, FakeLLM())                    # the same words from the same messages
    assert gold.counts(narrated)["labelled"] == 4


def test_the_report_counts_labels_and_says_how_many_are_needed(narrated):
    label(narrated, ["y", "n", "n", "q"])
    text = checks.format_report(ground(narrated, FakeEmbedder()))
    assert "your labels" in text and "(1 shown by their messages, 2 not)" in text
    assert "50 needed to calibrate: `conscience ground --label`" in text
    review = {f.name: f for f in verify_ground.run_checks(narrated)}[
        "enough of your labels to calibrate the verifier"]
    assert review.advisory and not review.ok and "3 of the 50" in review.detail


def test_with_nothing_narrated_there_is_nothing_to_label(story):
    build_selections(story, model_id=FAKE)
    narrate(story, FakeLLM(["You grew close."] * 6))
    assert label(story, ["y"])[1].startswith("No sentences to label")


def test_label_command_needs_no_model_and_asks_none(narrated, tmp_path, monkeypatch, capsys):
    import builtins

    import conscience.db
    from conscience.__main__ import main

    narrated.commit()
    monkeypatch.setattr(llm, "Ollama", lambda: pytest.fail("labelling must not reach a model"))
    monkeypatch.setattr(conscience.db, "MEMORY_DB", tmp_path / "memory.db")
    replies = iter(["y", "q"])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(replies))
    assert main(["ground", "--label"]) == 0
    assert "1 labelled now" in capsys.readouterr().out


def test_the_order_is_a_fixed_shuffle_whatever_order_the_sentences_come_in(narrated):
    found = claims(narrated)
    first = [c.key for c in gold.order(found)]
    assert [c.key for c in gold.order(list(reversed(found)))] == first
    assert [c.key for c in gold.order(found[1:] + found[:1])] == first


def test_each_label_is_saved_the_moment_it_is_given(narrated):
    """Seen from another connection mid-session: a crash after an answer loses nothing."""
    import sqlite3

    narrated.isolation_level = ""                 # as a fresh connection opens
    path = narrated.execute("PRAGMA database_list").fetchone()[2]
    seen = []

    def read(prompt):
        other = sqlite3.connect(path)
        seen.append(other.execute(
            "SELECT count(*) FROM sqlite_master WHERE name = 'gold_labels'").fetchone()[0]
            and other.execute("SELECT count(*) FROM gold_labels").fetchone()[0])
        other.close()
        return "y" if len(seen) < 3 else "q"

    import io
    gold.session(narrated, read=read, out=io.StringIO())
    assert seen == [0, 1, 2]


# --- M7.4: calibration and the number -------------------------------------------------------

from conscience.ground import calibrate  # noqa: E402
from conscience.ground.calibrate import Labelled, fit, held_out, wilson  # noqa: E402


def keys(n, side):
    """n claim keys that fall on the given side of the split."""
    out, i = [], 0
    while len(out) < n:
        k = f"key-{i}"
        if held_out(k) == side:
            out.append(k)
        i += 1
    return out


def rows_for(side, n, make):
    return [make(k, i) for i, k in enumerate(keys(n, side))]


def test_the_split_is_fixed_by_the_key_and_about_half():
    sample = [f"k{i}" for i in range(2000)]
    assert [held_out(k) for k in sample] == [held_out(k) for k in sample]
    assert 900 < sum(map(held_out, sample)) < 1100


def test_the_interval_is_wilsons():
    assert wilson(8, 10) == pytest.approx((0.4902, 0.9433), abs=1e-4)
    assert wilson(0, 10) == pytest.approx((0.0, 0.2775), abs=1e-4)
    assert wilson(10, 10)[1] == 1.0 and wilson(0, 0) == (0.0, 1.0)


def separable(k, i):
    """Low similarity unsupported, high supported, the middle told apart by a correct judge."""
    band = i % 3
    sim = (0.1, 0.45, 0.8)[band] + (i % 7) / 100
    label = "unsupported" if band == 0 or (band == 1 and i % 2) else "supported"
    return Labelled(k, sim, "no" if label == "unsupported" else "yes", label)


def test_a_verifier_that_can_be_right_is_fitted_to_be_right():
    rows = rows_for(False, 30, separable) + rows_for(True, 30, separable)
    f = fit(rows)
    assert (f.fitted_on, f.tested_on) == (30, 30)
    assert f.agreement == 1.0 and f.meets_bar
    assert f.judge_alone == 1.0


def test_with_equal_scores_the_judge_decides_the_most():
    rows = rows_for(False, 20, separable) + rows_for(True, 20, separable)
    assert fit(rows).low == calibrate.NEVER_BELOW


def test_the_fit_never_sees_the_held_out_half():
    """Held-out labels that contradict everything cannot move the cut."""
    def wrong_judge(k, i):          # the judge says yes to all; only similarity can reject
        r = separable(k, i)
        return Labelled(k, r.similarity, "yes", r.label)

    tune = rows_for(False, 30, wrong_judge)
    calm = fit(tune + rows_for(True, 30, wrong_judge))
    flipped = fit(tune + rows_for(True, 30, lambda k, i: Labelled(
        k, wrong_judge(k, i).similarity, wrong_judge(k, i).judge,
        "supported" if wrong_judge(k, i).label == "unsupported" else "unsupported")))
    assert calm.low == flipped.low
    assert calm.agreement > flipped.agreement


def test_agreement_is_scored_on_the_held_out_half_only():
    tune = rows_for(False, 20, separable)
    test = rows_for(True, 20, lambda k, i: Labelled(k, 0.9, "yes", "unsupported" if i < 5
                                                    else "supported"))
    f = fit(tune + test)
    assert f.agreement == calibrate.agreement(test, f.low) == 0.75
    assert f.interval == wilson(15, 20)


def test_undecided_counts_as_a_disagreement():
    rows = rows_for(False, 10, lambda k, i: Labelled(k, 0.45, "unparsed", "supported")) + \
        rows_for(True, 10, lambda k, i: Labelled(k, 0.45, "unparsed", "supported"))
    f = fit(rows)
    assert f.judge_alone is not None and f.judge_alone == 0.0


def test_without_a_judge_nothing_is_called_supported():
    def no_judge(k, i):
        r = separable(k, i)
        return Labelled(k, r.similarity, None, r.label)
    f = fit(rows_for(False, 30, no_judge) + rows_for(True, 30, no_judge))
    assert f.judge_alone is None
    assert f.agreement <= 1 - f.baseline       # only "not shown" labels can be agreed with
    assert f.similarity_alone > f.balanced     # similarity alone could accept; ground does not


def test_a_verifier_never_tested_on_a_shown_sentence_does_not_pass():
    """Only "not shown" labels held out: calling everything unsupported agrees 100%."""
    every_no = lambda k, i: Labelled(k, 0.1 + (i % 7) / 100, "no", "unsupported")  # noqa: E731
    f = fit(rows_for(False, 30, separable) + rows_for(True, 30, every_no))
    assert f.agreement == 1.0 and f.baseline == 0.0 and f.false_alarms == (0, 0)
    assert not f.meets_bar
    text = checks.format_report(report_with(agreement=1.0, baseline=0.0, caught=30,
                                            not_shown=30, false_alarms=0, shown=0))
    assert "BELOW the 85% bar: never tested on a sentence you said is shown" in text
    assert "so accepting is untested" in text
    assert "BY THE VERIFIER: not a measurement" in text


def test_an_empty_half_cannot_be_fitted():
    assert fit(rows_for(False, 10, separable)) is None


# --- end to end ------------------------------------------------------------------------

SIX = "\n".join(f"You and them talked about topic number {n} together. [{n}]" for n in range(1, 7))


@pytest.fixture
def many(story, monkeypatch):
    """Twelve sentences, every one labelled, and a minimum low enough to fit them."""
    build_selections(story, model_id=FAKE)
    narrate(story, FakeLLM([SIX] * 4))
    found = claims(story)
    assert len(found) == 12 and {held_out(c.key) for c in found} == {True, False}
    monkeypatch.setattr(gold, "MINIMUM", 10)
    supported = {c.key for c in found if c.position % 2 == 0}
    label(story, ["y" if c.key in supported else "n" for c in gold.order(found)])
    return story


def judged_right(conn):
    keep = {c.text for c in claims(conn) if c.position % 2 == 0}
    return FakeJudge({t: "yes" for t in keep}, default="no")


def test_enough_labels_calibrate_the_run_and_its_verdicts(many):
    r = ground(many, FakeEmbedder(), judged_right(many))
    assert r["calibrated"]
    run = many.execute("SELECT low, fitted_on, tested_on, agreement FROM ground_runs"
                       ).fetchone()
    assert run[1] + run[2] == 12 and run[3] == 1.0
    assert not failed(many)
    called = {(p, pos): v for p, pos, v in many.execute(
        "SELECT person_id, position, verdict FROM claim_checks")}
    assert all(v == ("supported" if pos % 2 == 0 else "unsupported")
               for (_, pos), v in called.items())


def test_the_report_gives_the_number_with_its_method(many):
    text = checks.format_report(ground(many, FakeEmbedder(), judged_right(many)))
    assert "PROVISIONAL" not in text
    assert "BY THE VERIFIER: 6 of 12 sentences (50%) are not shown by the messages they cite" in text
    assert "BY YOUR OWN JUDGEMENT: 6 of 12 sentences (50%" in text
    assert "agreement with you" in text and "100%" in text and "meets the 85% bar" in text
    assert "which it never saw" in text and "judge alone 100%" in text
    assert "calling everything supported would score" in text and "NO BETTER" not in text
    assert "BELOW the 100 the milestone asks for" in text
    assert "were refused for an uncited or unshown source" not in text or "0 (0%)" in text


def test_m6s_refusals_are_counted_before_any_check(many):
    narrate(many, type("Newer", (FakeLLM,), {"model_id": "fake-llm@newer"})(
        [SIX + "\nYou grew close."] * 8))
    text = checks.format_report(ground(many, FakeEmbedder(), judged_right(many)))
    # Every attempt has an uncited line, so each narration is asked 3 times: 2 x 3 x 7
    # lines, one refused in each — all attempts count, not only the one kept.
    assert "the narrator wrote 42 lines; 6 (14%) were refused" in text


def test_a_verifier_below_the_bar_says_so(many):
    text = checks.format_report(ground(many, FakeEmbedder(), FakeJudge(default="yes")))
    assert "BELOW the 85% bar" in text


def test_too_few_labels_leave_it_provisional(many, monkeypatch):
    monkeypatch.setattr(gold, "MINIMUM", 13)
    r = ground(many, FakeEmbedder(), judged_right(many))
    assert not r["calibrated"] and r["fit"] is None
    assert many.execute("SELECT agreement FROM ground_runs").fetchone()[0] is None


def test_labelling_after_the_run_asks_for_another(many):
    ground(many, FakeEmbedder(), judged_right(many))
    review = lambda: {f.name: f for f in verify_ground.run_checks(many)}[  # noqa: E731
        "the cut is the one your labels give now"]
    assert review().ok
    many.execute("UPDATE gold_answers SET label = 'supported'")
    assert not review().ok and review().advisory


def test_examples_show_the_catches_and_the_misses(many):
    import io

    from conscience.ground.display import show_examples

    ground(many, FakeEmbedder(), FakeJudge(default="yes"))
    out = io.StringIO()
    show_examples(many, 3, out)
    text = out.getvalue()
    assert "Sentences YOU labelled as not shown by the messages they cite: 6 of 12 labelled" in text
    assert text.count("— you said not shown\n") == 6
    assert "Where the verifier and your labels disagree" in text
    assert "you said not shown, it said supported" in text
    assert "a label it was scored on" in text or "a label it was fitted to" in text
    assert "    [1] " in text or "      [1] " in text


def test_examples_before_ground_say_what_to_run(narrated):
    import io

    from conscience.ground.display import show_examples

    narrated.execute("CREATE TABLE claim_checks (person_id, chat_kind, position, similarity,"
                     " judge, tier, verdict)")
    out = io.StringIO()
    show_examples(narrated, 3, out)
    assert "Run `uv run python -m conscience ground` first" in out.getvalue()


def test_the_calibrated_report_prints_no_text(many, tmp_path, monkeypatch, capsys):
    import conscience.db
    import conscience.retrieve.embed as embed
    from conscience.__main__ import main

    many.commit()
    monkeypatch.setattr(embed, "Embedder", FakeEmbedder)
    judge = judged_right(many)
    monkeypatch.setattr(llm, "Ollama", lambda: judge)
    monkeypatch.setattr(conscience.db, "MEMORY_DB", tmp_path / "memory.db")
    assert main(["ground"]) == 0
    out = capsys.readouterr()
    assert "BY THE VERIFIER" in out.out and "topic number" not in out.out + out.err
    assert main(["ground", "--examples", "-n", "2"]) == 0
    assert "topic number" in capsys.readouterr().out          # the owner's view does show it


def test_one_key_in_two_narrations_is_one_label_to_fit(narrated):
    from conscience.ground.checks import labelled

    found = claims(narrated)
    twin = found[0].__class__(found[1].person_id, "group", 9, found[0].text, found[0].key,
                              found[0].cited)
    both = {(c.person_id, c.chat_kind, c.position): "supported" for c in (found[0], twin)}
    rows = labelled([found[0], twin], [0.4, 0.4], {}, both)
    assert len(rows) == 1


def test_the_ungrounded_count_adds_both_tiers():
    r = {"claims": 10, "narrations": 2, "quantiles": [0.1, 0.5, 0.9],
         "tier1_unsupported": 3, "tier2_supported": 5, "tier2_unsupported": 2, "undecided": 0,
         "low": 0.3, "calibrated": True, "judge_model": "j",
         "gold": {"labelled": 60, "supported": 40, "unsupported": 20, "waiting": 0},
         "m6": {"lines": 0, "refused": 0},
         "fit": {"fitted_on": 30, "tested_on": 30, "agreement": 0.9, "agreement_low": 0.75,
                 "agreement_high": 0.97, "judge_alone": 0.8, "similarity_alone": 0.7,
                 "balanced": 0.82, "caught": 6, "not_shown": 8, "false_alarms": 1, "shown": 22,
                 "baseline": 22 / 30}}
    text = checks.format_report(r)
    assert "BY THE VERIFIER: 5 of 10 sentences (50%)" in text
    assert "(95% interval 75%–97%)" in text and "similarity alone 70%" in text
    assert "caught 6 of the 8 you said are not shown (75%, 95% interval" in text
    assert "flagged 1 of the 22 you said are shown, by mistake" in text
    assert "balanced accuracy 82%" in text and "meets the 85% bar" in text


def test_a_fit_that_switches_similarity_off_says_so_not_a_cut_of_minus_one():
    """With no "not shown" label, every cut above -1 only rejects sentences the
    owner accepted, so the fit switches similarity off. "-1.00" is not a cut."""
    from conscience.ground.calibrate import NEVER_BELOW

    r = {"claims": 10, "narrations": 2, "quantiles": [0.1, 0.5, 0.9],
         "tier1_unsupported": 0, "tier2_supported": 7, "tier2_unsupported": 3, "undecided": 0,
         "low": NEVER_BELOW, "calibrated": True, "judge_model": "j",
         "gold": {"labelled": 60, "supported": 60, "unsupported": 0, "waiting": 0},
         "m6": {"lines": 0, "refused": 0},
         "fit": {"fitted_on": 30, "tested_on": 30, "agreement": 0.7, "agreement_low": 0.5,
                 "agreement_high": 0.8, "judge_alone": None, "similarity_alone": 0.5,
                 "balanced": 0.7, "caught": 0, "not_shown": 0, "false_alarms": 9, "shown": 30,
                 "baseline": 1.0}}
    text = checks.format_report(r)
    assert "-1.00" not in text
    assert "similarity switched off: no sentence is rejected on it" in text
    assert "similarity switched off, the judge decides every sentence" in text
    r["low"] = 0.3
    text = checks.format_report(r)
    assert "similarity under 0.30" in text and "cut fitted to your labels: under 0.30" in text


def test_undecided_sentences_are_not_shown_as_caught(narrated):
    import io

    from conscience.ground.display import show_examples

    ground(narrated, Scripted(narrated, {FIRST: 0.45, SECOND: 0.45}), FakeJudge(default="hm"))
    out = io.StringIO()
    show_examples(narrated, 3, out)
    assert "is not calibrated to your labels yet: 0 of 4" in out.getvalue()


# --- few "not shown" labels: agreement alone would flatter a verifier that does nothing ------

def lopsided(k, i):
    """Mostly supported, as the owner's real labels were: 1 in 10 not shown. Similarity
    sees nothing; the judge is right."""
    label = "unsupported" if i % 10 == 0 else "supported"
    return Labelled(k, 0.5 + (i % 7) / 100, "no" if label == "unsupported" else "yes", label)


def test_the_fit_weighs_both_kinds_of_label_equally():
    """Plain agreement would let the 1-in-10 "not shown" be thrown away; balanced cannot."""
    def judge_wrong_on_negatives(k, i):
        r = lopsided(k, i)
        return Labelled(k, 0.2 if r.label == "unsupported" else r.similarity, "yes", r.label)
    rows = rows_for(False, 40, judge_wrong_on_negatives) + rows_for(True, 40, judge_wrong_on_negatives)
    f = fit(rows)
    assert f.caught == (4, 4)               # low similarity catches what the judge waves through
    assert f.balanced == 1.0


def test_balanced_accuracy_is_the_mean_of_each_kind():
    rows = [Labelled("a", 0.9, "yes", "supported"), Labelled("b", 0.9, "yes", "supported"),
            Labelled("c", 0.9, "yes", "supported"), Labelled("d", 0.9, "yes", "unsupported")]
    assert calibrate.agreement(rows, 0.5) == 0.75
    assert calibrate.balanced(rows, 0.5) == 0.5
    assert calibrate.balanced(rows[:3], 0.5) == 1.0     # one kind only: its own agreement
    assert calibrate.balanced([], 0.5) == 0.0


def test_catches_false_alarms_and_the_do_nothing_baseline_are_counted_on_held_out_labels():
    def mixed(k, i):
        r = lopsided(k, i)
        judge = r.judge if i % 5 else ("yes" if r.judge == "no" else "no")   # 1 in 5 wrong
        return Labelled(k, r.similarity, judge, r.label)
    test = rows_for(True, 40, mixed)
    f = fit(rows_for(False, 40, lopsided) + test)
    called = [verdict(r.similarity, r.judge, f.low)[0] for r in test]
    no = [c for c, r in zip(called, test) if r.label == "unsupported"]
    yes = [c for c, r in zip(called, test) if r.label == "supported"]
    assert f.caught == (no.count("unsupported"), len(no)) and len(no) == 4
    assert f.false_alarms == (yes.count("unsupported"), len(yes))
    assert f.baseline == len(yes) / 40 == 0.9


def test_beating_85_percent_is_not_enough_if_doing_nothing_scores_higher():
    f = calibrate.Fit(0.3, 40, 40, 0.88, (0.7, 0.95), None, 0.5, 0.5, (0, 4), (1, 36), 0.9)
    assert not f.meets_bar
    g = calibrate.Fit(0.3, 40, 40, 0.95, (0.8, 0.99), None, 0.5, 0.9, (3, 4), (1, 36), 0.9)
    assert g.meets_bar


def report_with(**fit):
    base = {"fitted_on": 40, "tested_on": 40, "agreement": 0.9, "agreement_low": 0.77,
            "agreement_high": 0.96, "judge_alone": 0.5, "similarity_alone": 0.5, "balanced": 0.5,
            "caught": 0, "not_shown": 4, "false_alarms": 0, "shown": 36, "baseline": 0.9}
    return {"claims": 130, "narrations": 25, "quantiles": [0.3, 0.66, 0.8],
            "tier1_unsupported": 0, "tier2_supported": 130,
            "tier2_unsupported": 0, "undecided": 0, "low": -1.0,
            "calibrated": True, "judge_model": "j",
            "gold": {"labelled": 94, "supported": 87, "unsupported": 7, "waiting": 0},
            "m6": {"lines": 0, "refused": 0}, "fit": {**base, **fit}}


def test_a_verifier_that_calls_everything_supported_is_named_as_such():
    text = checks.format_report(report_with())
    assert "calling everything supported would score 90% — the verifier does NO BETTER" in text
    assert "caught 0 of the 4 you said are not shown (0%" in text
    assert "BELOW the 85% bar: above it only by calling things supported" in text
    assert ("BY THE VERIFIER: not a measurement. It is below the bar, so the 0 of 130 it flags"
            " say nothing about the sentences; your own rate above is the number") in text


def test_no_not_shown_label_held_out_means_catching_is_untested():
    text = checks.format_report(report_with(caught=0, not_shown=0, shown=40, baseline=1.0))
    assert "none in the held-out half, so catching is untested" in text


def test_one_kind_of_label_held_out_means_balanced_accuracy_is_untested():
    for held in ({"not_shown": 0, "shown": 40}, {"not_shown": 40, "shown": 0}):
        text = checks.format_report(report_with(balanced=0.97, similarity_alone=1.0, **held))
        assert "balanced accuracy untested: the held-out half has only one kind of label" in text
        assert "balanced accuracy 97%" not in text and "similarity alone" not in text
    text = checks.format_report(report_with(balanced=0.82))
    assert "balanced accuracy 82%" in text and "untested" not in text.split("balanced")[1][:20]


def test_thresholds_fitted_with_no_not_shown_label_are_called_arbitrary():
    r = report_with()
    assert "arbitrary" not in checks.format_report(r)
    r["gold"] = {"labelled": 129, "supported": 129, "unsupported": 0, "waiting": 0}
    assert ('arbitrary: none of your labels says "not shown", so there is nothing to tell apart'
            in checks.format_report(r))


def test_your_own_rate_is_given_with_its_interval_and_what_is_unlabelled():
    text = checks.format_report(report_with())
    lo, hi = wilson(7, 94)
    assert (f"BY YOUR OWN JUDGEMENT: 7 of 94 sentences (7%, 95% interval"
            f" {checks.pct(lo)}–{checks.pct(hi)})") in text
    assert "36 not labelled yet" in text


def test_your_own_rate_shows_before_any_calibration(narrated):
    label(narrated, ["y", "n", "q"])
    text = checks.format_report(ground(narrated, FakeEmbedder()))
    assert "BY YOUR OWN JUDGEMENT: 1 of 2 sentences (50%" in text and "PROVISIONAL" in text


def test_catching_rare_fabrications_is_worth_a_few_false_alarms():
    """The case plain agreement gets wrong. The judge waves everything through; a
    similarity cut catches all the "not shown" sentences but also flags 5 shown ones.
    Plain agreement prefers to catch nothing (90% vs 87.5%); balanced takes the cut."""
    def costly(k, i):
        label = "unsupported" if i % 10 == 0 else "supported"
        low = label == "unsupported" or i % 10 == 1 or i % 40 == 2
        return Labelled(k, 0.40 if low else 0.8, "yes", label)
    tune = rows_for(False, 40, costly)
    assert calibrate.agreement(tune, -1.0) > calibrate.agreement(tune, 0.41)
    f = fit(tune + rows_for(True, 40, costly))
    assert f.caught == (4, 4) and f.false_alarms == (5, 36)


def test_the_stored_catches_and_false_alarms_reach_the_report(many):
    import re

    text = checks.format_report(ground(many, FakeEmbedder(), judged_right(many)))
    caught, of = map(int, re.search(r"caught (\d+) of the (\d+) you said are not shown", text).groups())
    flagged, shown = map(int, re.search(r"flagged (\d+) of the (\d+) you said are shown", text).groups())
    tested = int(re.search(r"scored on the other (\d+)", text).group(1))
    assert caught == of > 0 and flagged == 0 and of + shown == tested


def test_a_verifier_below_the_bar_on_its_own_merits_gives_no_rate(many):
    """The real first run: harsh judge, worse than chance. Its count is not a number."""
    text = checks.format_report(ground(many, FakeEmbedder(), FakeJudge(default="no")))
    assert "BELOW the 85% bar" in text
    assert "BY THE VERIFIER: not a measurement" in text
    assert "BY YOUR OWN JUDGEMENT: 6 of 12" in text


def examples(conn, n=3):
    import io

    from conscience.ground.display import show_examples

    out = io.StringIO()
    show_examples(conn, n, out)
    return out.getvalue()


def test_a_verifier_that_passed_shows_catches(many):
    ground(many, FakeEmbedder(), judged_right(many))
    text = examples(many)
    assert "\n\nCaught by the verifier: 6 of 12" in text and "NOT caught" not in text
    assert "Quote the catches you choose" in text


def test_a_verifier_below_the_bar_shows_flags_not_catches(many):
    ground(many, FakeEmbedder(), FakeJudge(default="no"))
    text = examples(many)
    assert "Flagged by the verifier — NOT caught fabrications, because it is below the bar" in text
    assert "Caught by the verifier" not in text
    assert "Quote from the sentences you labelled not shown" in text


def test_an_uncalibrated_verifier_shows_flags_not_catches(narrated):
    ground(narrated, FakeEmbedder(), FakeJudge(default="no"))
    text = examples(narrated)
    assert "because it is not calibrated to your labels yet" in text
    assert "Sentences YOU labelled as not shown by the messages they cite: 0 of 0 labelled" in text


@pytest.mark.parametrize("answer", ["y", "d"])
def test_examples_after_a_label_changes_show_flags_not_catches(many, answer):
    """The pass was scored on labels that have since changed: no catch is
    confirmed until `ground` runs again."""
    ground(many, FakeEmbedder(), judged_right(many))
    assert "Caught by the verifier" in examples(many)
    review(many, [answer, "q"], only="n")
    text = examples(many)
    assert "NOT caught fabrications, because it is not known to be calibrated to your labels" in text
    assert "Caught by the verifier" not in text and "Quote the catches" not in text
    assert "a label it was" not in text
    if answer == "y":
        ground(many, FakeEmbedder(), judged_right(many))
        assert "not known to be calibrated" not in examples(many)


def test_examples_of_a_failed_run_whose_labels_changed_say_so(many):
    ground(many, FakeEmbedder(), FakeJudge(default="no"))
    review(many, ["n", "q"], only="y")
    text = examples(many)
    assert "not known to be calibrated" in text and "is below the bar" not in text


def test_a_label_change_that_leaves_cut_and_agreement_alone_is_still_stale(many, monkeypatch):
    """One label fewer on the fitting side: the held-out score cannot move."""
    monkeypatch.setattr(gold, "MINIMUM", 5)
    ground(many, FakeEmbedder(), judged_right(many))
    key = next(c.key for c in claims(many) if not held_out(c.key))
    many.execute("DELETE FROM gold_answers WHERE claim_key = ?", (key,))
    many.execute("DELETE FROM gold_labels WHERE claim_key = ?", (key,))
    assert not checks.calibration_current(many, claims(many))
    assert "Caught by the verifier" not in examples(many)


def _unlabel(conn, claim):
    """Take one label away; returns what puts it back."""
    rows = {name: conn.execute(f"SELECT * FROM {name} WHERE claim_key = ?", (claim.key,)).fetchall()
            for name in ("gold_labels", "gold_answers")}
    for name in rows:
        conn.execute(f"DELETE FROM {name} WHERE claim_key = ?", (claim.key,))

    def back():
        for name, had in rows.items():
            for row in had:
                conn.execute(f"INSERT INTO {name} VALUES ({', '.join('?' * len(row))})", row)
    return back


def test_a_label_swapped_for_one_that_scores_the_same_is_stale(many):
    """One held-out label replaced by another of the same kind: every number of
    the calibration stays, but the new label was never in it."""
    class Alike(FakeEmbedder):
        """Every sentence equally like its sources, so no score tells two labels apart."""
        def encode(self, texts):
            return np.tile([1.0, 0.0], (len(texts), 1))

    numbers = lambda: many.execute(  # noqa: E731
        "SELECT low, fitted_on, tested_on, agreement, judge_alone, similarity_alone, balanced,"
        " caught, not_shown, false_alarms, shown, baseline FROM ground_runs").fetchone()
    held = [c for c in claims(many) if held_out(c.key)]
    was, now = next((a, b) for a, b in itertools.combinations(held, 2)
                    if a.position % 2 == b.position % 2)
    label_now = _unlabel(many, now)
    ground(many, Alike(), judged_right(many))
    before = numbers()
    assert checks.calibration_current(many, claims(many))
    label_was = _unlabel(many, was)
    label_now()
    assert not checks.calibration_current(many, claims(many))
    text = examples(many)
    assert "Caught by the verifier" not in text and "a label it was" not in text
    cut = {f.name: f for f in verify_ground.run_checks(many)}[
        "the cut is the one your labels give now"]
    assert not cut.ok and cut.advisory
    ground(many, Alike(), judged_right(many))
    assert numbers() == before                       # the scores alone could not tell
    assert checks.calibration_current(many, claims(many))
    _unlabel(many, now)
    label_was()                                      # the first labels again, the second run
    assert not checks.calibration_current(many, claims(many))


def test_a_label_put_back_as_it_was_is_current_again(many):
    ground(many, FakeEmbedder(), judged_right(many))
    back = _unlabel(many, claims(many)[0])
    assert not checks.calibration_current(many, claims(many))
    back()
    assert checks.calibration_current(many, claims(many))


def test_a_run_from_before_fingerprints_confirms_nothing_until_run_again(many):
    ground(many, FakeEmbedder(), judged_right(many))
    many.execute("ALTER TABLE ground_runs DROP COLUMN labels_fingerprint")
    assert "not known to be calibrated" in examples(many)
    assert not failed(many)                          # a nudge, not a fault
    ground(many, FakeEmbedder(), judged_right(many))
    assert "Caught by the verifier" in examples(many)


def test_an_uncalibrated_run_is_current_until_there_are_labels_to_fit(many, monkeypatch):
    monkeypatch.setattr(gold, "MINIMUM", 13)
    ground(many, FakeEmbedder(), judged_right(many))
    _unlabel(many, claims(many)[0])
    assert checks.calibration_current(many, claims(many))
    monkeypatch.setattr(gold, "MINIMUM", 10)
    assert not checks.calibration_current(many, claims(many))


def test_passing_means_the_bar_and_beating_doing_nothing(many):
    from conscience.ground.checks import verifier_passes

    ground(many, FakeEmbedder(), judged_right(many))
    assert verifier_passes(many) is True
    many.execute("UPDATE ground_runs SET agreement = 0.9, baseline = 0.95")
    assert verifier_passes(many) is False
    many.execute("UPDATE ground_runs SET agreement = 0.8, baseline = 0.5")
    assert verifier_passes(many) is False


# --- going back over labels --------------------------------------------------------------

def review(conn, answers, **kw):
    import io

    out = io.StringIO()
    feed = iter(answers)

    def read(prompt):
        out.write(prompt)
        try:
            return next(feed)
        except StopIteration:
            raise EOFError from None

    done = gold.review(conn, read=read, out=out, **kw)
    return done, out.getvalue()


def labelled_all(conn, answers=("y", "n", "y", "n")):
    label(conn, list(answers))
    return {c.text: v for c, v in ((c, gold.labels(conn).get(c.key)) for c in gold.order(claims(conn)))}


def test_keep_change_and_delete_each_take_effect(narrated):
    first = [c for c in gold.order(claims(narrated))]
    labelled_all(narrated)                    # y n y n, in labelling order
    done, out = review(narrated, ["", "y", "d", "k"])
    have = gold.labels(narrated)
    assert have.get(first[0].key) == "supported"           # kept
    assert have.get(first[1].key) == "supported"           # n -> y
    assert first[2].key not in have                        # deleted
    assert have.get(first[3].key) == "unsupported"         # kept
    assert done == {"reviewed": 4, "changed": 1, "deleted": 1}
    assert "4 reviewed: 1 changed, 1 deleted." in out


def test_giving_the_same_answer_again_is_not_a_change(narrated):
    labelled_all(narrated)
    done, _ = review(narrated, ["y", "n", "q"])
    assert done["changed"] == 0 and done["reviewed"] == 2


def test_a_deleted_label_is_asked_again_by_the_labelling_session(narrated):
    labelled_all(narrated)
    first = gold.order(claims(narrated))[0]
    review(narrated, ["d", "q"])
    added, out = label(narrated, ["n"])
    assert added == 1 and f"  {first.text}" in out
    assert gold.labels(narrated)[first.key] == "unsupported"


def test_only_shows_the_labels_with_that_answer(narrated):
    labelled_all(narrated)
    done, out = review(narrated, ["k", "k", "k"], only="n")
    assert done["reviewed"] == 2 and "— 1 of 2 —" in out and "— 3 of" not in out
    assert out.count("your label: n — they do not") == 2


def test_each_sentence_shows_your_label_and_its_messages_but_not_the_verifier(narrated):
    labelled_all(narrated)
    ground(narrated, Scripted(narrated, {FIRST: 0.45, SECOND: 0.9}), FakeJudge({FIRST: "no"}))
    first = gold.order(claims(narrated))[0]
    _, out = review(narrated, ["q"])
    assert "your label: y — the messages show it" in out and f"  {first.text}" in out
    for c in first.cited:
        assert f"    [{c.number}] {c.speaker}: {c.text}" in out
    for hint in ("similarity", "judge", "verdict", "0.45", "tier"):
        assert hint not in out.lower()


def test_anything_else_is_asked_again_and_running_out_saves_what_was_done(narrated):
    labelled_all(narrated)
    done, out = review(narrated, ["maybe", "n"])
    assert out.count("Type Enter, k, y, n, d or q.") == 1
    assert done == {"reviewed": 1, "changed": 1, "deleted": 0}


def test_each_change_is_saved_the_moment_it_is_made(narrated):
    import sqlite3

    labelled_all(narrated)
    narrated.isolation_level = ""
    path = narrated.execute("PRAGMA database_list").fetchone()[2]
    seen = []

    def read(prompt):
        other = sqlite3.connect(path)
        seen.append(other.execute(
            "SELECT count(*) FROM gold_labels WHERE label = 'unsupported'").fetchone()[0])
        other.close()
        return "n" if len(seen) < 3 else "q"

    import io
    gold.review(narrated, read=read, out=io.StringIO())
    assert seen == [2, 3, 3]          # first y->n saved before the next is asked


def test_nothing_to_review_is_said_plainly(narrated):
    assert review(narrated, [])[1].startswith("No labels to review.")
    labelled_all(narrated, ("y", "y", "y", "y"))
    assert review(narrated, [], only="n")[1].startswith("No labels to review marked n.")


def test_review_command_needs_no_model(narrated, tmp_path, monkeypatch, capsys):
    import builtins

    import conscience.db
    from conscience.__main__ import main

    labelled_all(narrated)
    narrated.commit()
    monkeypatch.setattr(llm, "Ollama", lambda: pytest.fail("reviewing must not reach a model"))
    monkeypatch.setattr(conscience.db, "MEMORY_DB", tmp_path / "memory.db")
    # The first "n" label, not the first label: --only must reach the review.
    replies = iter(["y", "q"])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(replies))
    assert main(["ground", "--labelled", "--only", "n"]) == 0
    assert "1 reviewed: 1 changed, 0 deleted." in capsys.readouterr().out


def test_answers_are_read_in_any_case(narrated):
    labelled_all(narrated)
    done, _ = review(narrated, ["N", "Y", "K", "Q"])
    assert done == {"reviewed": 3, "changed": 2, "deleted": 0}


# --- judge-2: the dates the narrator saw ---------------------------------------------------

def heading_above(prompt: str, line: str) -> str:
    """The date heading the prompt shows above a numbered line."""
    lines = prompt.splitlines()
    i = lines.index(line)
    return next(x for x in reversed(lines[:i]) if x and not x.startswith("["))


def test_each_cited_message_carries_the_date_the_prompt_showed_above_it(narrated):
    for c in claims(narrated):
        prompt = build(narrated, c.person_id, c.chat_kind).user
        for x in c.cited:
            assert x.day == heading_above(prompt, f"[{x.number}] {x.speaker}: {x.text}")


def test_the_judge_sees_the_dates_as_the_prompt_laid_them_out(narrated):
    for c in claims(narrated):
        q = judges.question(c)
        prompt = build(narrated, c.person_id, c.chat_kind).user.splitlines()
        block = q.split("Messages:\n", 1)[1].split("\n\nStatement:", 1)[0].splitlines()
        assert block == c.shown().splitlines()
        assert [x for x in block if not x.startswith("[")] == \
            [x for x in dict.fromkeys(y.day for y in c.cited)]
        assert all(x in prompt for x in block)


def test_a_heading_is_given_once_for_consecutive_messages_on_one_day():
    from conscience.ground.evidence import Cited, Claim

    c = Claim(1, "direct", 0, "s", "k", (Cited(1, "you", "a", "Sat 3 May 2025"),
                                         Cited(2, "Sam", "b", "Sat 3 May 2025"),
                                         Cited(5, "Sam", "c", "Mon 12 May 2025")))
    assert c.shown("  ") == ("  Sat 3 May 2025\n  [1] you: a\n  [2] Sam: b\n"
                             "  Mon 12 May 2025\n  [5] Sam: c")


def test_without_its_window_a_message_is_dated_by_its_own_day(narrated):
    from conscience.narrate.prompt import heading

    narrated.execute("DELETE FROM selections")
    for c in claims(narrated):
        for x in c.cited:
            ts = narrated.execute(
                "SELECT m.ts_unix FROM narration_messages nm JOIN messages m ON m.id = nm.message_id"
                " WHERE nm.person_id = ? AND nm.chat_kind = ? AND nm.number = ?",
                (c.person_id, c.chat_kind, x.number)).fetchone()[0]
            assert x.day == heading(ts)


def test_judge_1_is_still_the_question_it_was_and_judge_2_is_another():
    assert judges.wording_hash(rendering=None) == judges.VERSIONS["judge-1"]
    assert judges.JUDGE_VERSION == "judge-2" and judges.RENDERING == "dated"
    assert judges.CURRENT == judges.Question("judge-2", judges.SYSTEM, judges.USER)


def test_labelling_and_reviewing_show_the_dates_too(narrated):
    first = gold.order(claims(narrated))[0]
    _, out = label(narrated, ["y", "q"])
    assert first.shown("    ") in out
    _, out = review(narrated, ["q"])
    assert first.shown("    ") in out


@pytest.mark.parametrize("older", [False, True])
def test_a_message_past_midnight_keeps_its_windows_heading(narrated, older):
    """The prompt dates a window by its first message; one sent after midnight in
    that window is still shown under the earlier day, so the judge must see it there
    — on an older database too, where the heading is rebuilt from the windows."""
    if older:
        narrated.execute("UPDATE narration_messages SET speaker = NULL, text = NULL, day = NULL")
    c = claims(narrated)[0]
    last = c.cited[-1]
    before = last.day
    narrated.execute(
        "UPDATE messages SET ts_unix = ts_unix + 86400 WHERE id = (SELECT message_id FROM"
        " narration_messages WHERE person_id = ? AND chat_kind = ? AND number = ?)",
        (c.person_id, c.chat_kind, last.number))
    again = next(x for x in claims(narrated) if x.position == c.position
                 and x.person_id == c.person_id and x.chat_kind == c.chat_kind)
    assert again.cited[-1].day == before


# --- judge trials -----------------------------------------------------------------------

from conscience.ground import trial  # noqa: E402


class ByWording(FakeJudge):
    """Answers by which question it is asked: the fair wording says yes, the rest no."""
    def generate(self, system, user, *, seed, **options):
        super().generate(system, user, seed=seed, **options)
        return Reply("yes" if system == trial.FAIR_SYSTEM else "no", "stop", 80, 1, 0.01)


def test_a_variant_asks_with_its_own_wording_and_options():
    from conscience.ground.evidence import Cited, Claim

    c = Claim(1, "direct", 0, "You met.", "k", (Cited(1, "you", "hi", "Sat 3 May 2025"),))
    fair = trial.VARIANTS["fair"]
    assert fair.ask(c) == judges.USER.format(messages=c.shown(), statement="You met.")
    assert fair.generate_options() == {}
    assert trial.VARIANTS["think"].generate_options() == {"think": True, "num_predict": 4096}
    assert trial.VARIANTS["current"] is judges.CURRENT


def test_a_variants_name_changes_with_how_it_asks():
    assert trial._named("x", "s", "u", False) != trial._named("x", "s2", "u", False)
    assert trial._named("x", "s", "u", False) != trial._named("x", "s", "u", True)
    assert trial.VARIANTS["fair"].version.startswith("fair-1@")


def test_variants_answers_sit_side_by_side_and_ground_keeps_its_own(narrated):
    label(narrated, ["y", "n", "y", "n"])
    ground(narrated, FakeEmbedder(), FakeJudge())
    judge = ByWording()
    r = trial.run(narrated, judge, ["current", "fair"])
    assert r["current"]["asked"] == 0                 # ground already asked these
    assert r["fair"]["asked"] == 4
    again = FakeJudge()
    ground(narrated, FakeEmbedder(), again)
    assert again.asked == []                          # the trial pruned nothing of ground's
    versions = {v for (v,) in narrated.execute("SELECT DISTINCT version FROM judgements")}
    assert versions == {"judge-2", trial.VARIANTS["fair"].version}


def test_a_trial_never_prunes_answers_about_unlabelled_sentences(narrated):
    ground(narrated, FakeEmbedder(), FakeJudge())     # all 4 answered
    label(narrated, ["y", "q"])                       # only 1 labelled
    trial.run(narrated, ByWording(), ["fair"])
    assert narrated.execute("SELECT count(*) FROM judgements WHERE version = 'judge-2'"
                            ).fetchone()[0] == 4


def test_the_judge_alone_is_scored_on_every_label():
    from conscience.ground.evidence import Claim

    class Conn:
        pass

    found = [Claim(1, "d", i, f"s{i}", f"k{i}", ()) for i in range(7)]
    have = {"k0": "unsupported", "k1": "unsupported", "k6": "unsupported", "k2": "supported",
            "k3": "supported", "k4": "supported", "k5": "supported"}
    answers = {(1, "d", 0): "no", (1, "d", 1): "yes", (1, "d", 6): "unparsed",
               (1, "d", 2): "no", (1, "d", 3): "yes", (1, "d", 4): "unparsed",
               (1, "d", 5): "yes"}
    import conscience.ground.gold as g
    old = g.matching
    g.matching = lambda conn, found: {(c.person_id, c.chat_kind, c.position): have[c.key]
                                      for c in found}
    try:
        r = trial.score(Conn(), found, answers)
    finally:
        g.matching = old
    # An unparsed answer is neither a catch nor a false alarm: only a plain no is.
    assert r["caught"] == (1, 3) and r["false_alarms"] == (1, 4) and r["unparsed"] == 2
    # Agreement with your no: 1 of 3; with your yes: 2 of 4 (the unparsed one disagrees).
    assert r["balanced"] == pytest.approx((1 / 3 + 2 / 4) / 2)
    assert r["sentences"] == 7 and r["caught_interval"] == wilson(1, 3)


def test_a_sample_keeps_every_rejection_and_some_acceptances(narrated):
    label(narrated, ["y", "n", "y", "y"])
    every = trial.sample(narrated)
    assert len(every) == 4
    some = trial.sample(narrated, extra_shown=1)
    have = gold.labels(narrated)
    assert len(some) == 2 and sorted(have[c.key] for c in some) == ["supported", "unsupported"]
    assert [c.key for c in some] == [c.key for c in every if c in some]   # the fixed order


def test_thinking_is_only_turned_on_for_the_think_variant(narrated):
    label(narrated, ["y", "n", "y", "n"])
    judge = ByWording()
    trial.run(narrated, judge, ["current", "fair", "think"])
    assert judge.options == [{}] * 8 + [{"think": True, "num_predict": 4096}] * 4


def test_the_results_table_reads_counts_only(narrated):
    label(narrated, ["y", "n", "y", "n"])
    text = trial.format_results(trial.run(narrated, ByWording(), ["current", "fair"]))
    assert "current" in text and "fair" in text
    lines = {line.split()[0]: line for line in text.splitlines()[1:3]}
    # current says no to everything: both of your no, and both of your yes
    assert " 2 of 2 " in lines["current"] and lines["current"].count("2 of 2") == 2
    assert lines["fair"].count("0 of 2") == 2                      # yes to everything
    for c in claims(narrated):
        assert c.text not in text


def test_trial_balanced_accuracy_is_untested_with_one_kind_of_label(narrated):
    for answers in (["y", "y", "y", "y"], ["n", "n", "n", "n"]):
        gold.ensure(narrated)
        forget_labels(narrated)
        label(narrated, answers)
        line = trial.format_results(trial.run(narrated, ByWording(), ["fair"])).splitlines()[1]
        assert line.split()[1] == "untested" and "%" not in line
    forget_labels(narrated)
    label(narrated, ["y", "n", "y", "n"])
    line = trial.format_results(trial.run(narrated, ByWording(), ["fair"])).splitlines()[1]
    assert line.split()[1] == "50%"


def test_the_trial_script_prints_counts_and_needs_labels(narrated, capsys):
    import importlib.util
    import io
    from pathlib import Path as P

    spec = importlib.util.spec_from_file_location(
        "judge_trial", P(__file__).resolve().parents[1] / "scripts" / "judge_trial.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    db = P(narrated.execute("PRAGMA database_list").fetchone()[2])
    narrated.commit()
    out = io.StringIO()
    assert script.main(["--variants", "fair"], db=db, model=ByWording(), out=out) == 1
    assert "No labels yet" in out.getvalue()
    label(narrated, ["y", "n", "q"])
    narrated.commit()
    out = io.StringIO()
    assert script.main(["--variants", "fair", "current", "--sample", "1"], db=db,
                       model=ByWording(), out=out) == 0
    text = out.getvalue()
    assert text.splitlines()[1].startswith("fair") and "1 of 1" in text
    for c in claims(narrated):
        assert c.text not in text + capsys.readouterr().err


def test_the_answer_cache_key_does_not_depend_on_the_wording(narrated, monkeypatch):
    before = [judges.evidence_hash(c) for c in claims(narrated)]
    monkeypatch.setattr(judges, "CURRENT", judges.Question("judge-x", "other rules", "{messages} / {statement}"))
    assert [judges.evidence_hash(c) for c in claims(narrated)] == before


# --- a label answers for the evidence it was given on -------------------------------------

def _edit_and_narrate_again(conn):
    """Edit the message behind number 1 and narrate again: the same sentences,
    citing the same messages, now showing other text."""
    before = {c.key: c.shown() for c in claims(conn)}
    conn.execute("UPDATE messages SET text = 'edited after the fact' WHERE id ="
                 " (SELECT message_id FROM narration_messages WHERE number = 1 LIMIT 1)")
    narrate(conn, FakeLLM())
    after = {c.key: c.shown() for c in claims(conn)}
    assert after.keys() == before.keys()
    return {k for k in after if after[k] != before[k]}


def test_a_label_stops_counting_when_its_cited_text_changes(narrated):
    """Before anything is narrated again: the label was given on other text."""
    label(narrated, ["y"])
    assert gold.counts(narrated)["labelled"] == 1
    c = next(c for c in claims(narrated) if c.key in gold.labels(narrated))
    narrated.execute("UPDATE messages SET text = 'edited after the fact' WHERE id ="
                     " (SELECT message_id FROM narration_messages WHERE person_id = ?"
                     " AND chat_kind = ? AND number = ?)",
                     (c.person_id, c.chat_kind, c.cited[0].number))
    assert gold.counts(narrated)["labelled"] == 0


def test_a_label_on_changed_evidence_comes_up_again(narrated):
    label(narrated, ["y", "y", "n", "n"])
    assert gold.counts(narrated)["labelled"] == 4
    changed = _edit_and_narrate_again(narrated)
    assert changed
    n = gold.counts(narrated)
    assert n["review"] == len(changed) and n["labelled"] == 4 - len(changed)
    assert set(gold.sort(narrated)["review"]) == changed
    added, out = label(narrated, ["n"] * len(changed))
    assert added == len(changed) and "with its messages shown differently" in out
    n = gold.counts(narrated)
    assert (n["labelled"], n["review"], n["waiting"]) == (4, 0, 0)
    assert {k: v for k, v in gold.labels(narrated).items() if k in changed} == {
        k: "unsupported" for k in changed}


def test_undoing_a_label_given_again_puts_the_old_one_back(narrated):
    label(narrated, ["y", "y", "y", "y"])
    narrated.execute("UPDATE messages SET text = 'edited after the fact' WHERE id IN"
                     " (SELECT message_id FROM narration_messages WHERE number = 1)")
    narrate(narrated, FakeLLM())
    again = gold.sort(narrated)["review"]
    assert len(again) >= 2              # so the first one asked is one to label again

    def tables():
        return (sorted(map(tuple, narrated.execute("SELECT * FROM gold_labels"))),
                sorted(map(tuple, narrated.execute("SELECT * FROM gold_answers"))))
    before = tables()
    added, out = label(narrated, ["n", "u", "q"])
    assert "(last label undone)" in out and tables() == before
    assert gold.sort(narrated)["review"] == again


def test_a_label_from_before_fingerprints_is_tied_on_first_sight(narrated):
    """Labels given before gold_answers existed have no fingerprint: they are
    taken as given on what their sentence shows when first seen current, and
    from then on behave like any other."""
    label(narrated, ["y", "y", "n", "n"])
    narrated.execute("DELETE FROM gold_answers")
    assert gold.counts(narrated)["labelled"] == 4          # counted, not yet tied
    ground(narrated, FakeEmbedder())
    assert narrated.execute("SELECT count(*) FROM gold_answers").fetchone()[0] == 4
    changed = _edit_and_narrate_again(narrated)
    assert gold.counts(narrated)["review"] == len(changed) > 0


def test_a_label_on_a_sentence_not_current_waits_and_is_not_asked(narrated):
    label(narrated, ["y", "y", "n", "n"])
    narrated.execute("UPDATE messages SET text = 'edited after the fact' WHERE id ="
                     " (SELECT message_id FROM narration_messages WHERE number = 1 LIMIT 1)")
    stale = {c.key for c in claims(narrated) if not c.current}
    assert stale
    n = gold.counts(narrated)
    assert n["waiting"] == len(stale) and n["labelled"] == 4 - len(stale) and n["review"] == 0
    added, out = label(narrated, [])
    assert added == 0 and "Every one of the" not in out
    assert f"{len(stale)} wait until `conscience narrate` writes them again" in out


def test_changing_a_label_in_review_records_its_evidence_and_deleting_drops_it(narrated):
    label(narrated, ["y", "y", "y", "y"])
    narrated.execute("DELETE FROM gold_answers")
    review(narrated, ["n", "d", "q"])
    on = dict(narrated.execute("SELECT claim_key, evidence_hash FROM gold_answers"))
    given = dict(narrated.execute("SELECT claim_key, label FROM gold_labels"))
    assert len(given) == 3 and set(on) == set(given)      # tied on review; the deleted one gone
    assert sorted(given.values()) == ["supported", "supported", "unsupported"]


# --- verdicts are kept only for the sentences they were about ---------------------------

def test_sentences_changed_while_checking_keep_the_last_result(narrated):
    """narrate run alongside: the sentences change while the judge is asked.
    Those verdicts are about sentences that are gone, so none are kept."""
    from conscience.ground import ClaimsChanged

    ground(narrated, FakeEmbedder(), FakeJudge())
    before = (sorted(map(tuple, narrated.execute("SELECT * FROM claim_checks"))),
              narrated.execute("SELECT count(*) FROM ground_runs").fetchone()[0])

    class Alongside(FakeJudge):
        def generate(self, system, user, **kw):
            narrated.execute("UPDATE claims SET text = 'You and them said something else.'"
                             " WHERE position = 0")
            return super().generate(system, user, **kw)

    narrated.execute("DELETE FROM judgements")             # so the judge is asked again
    with pytest.raises(ClaimsChanged):
        ground(narrated, FakeEmbedder(), Alongside())
    after = (sorted(map(tuple, narrated.execute("SELECT * FROM claim_checks"))),
             narrated.execute("SELECT count(*) FROM ground_runs").fetchone()[0])
    assert after == before


def test_unchanged_sentences_are_kept_as_checked(narrated):
    r = ground(narrated, FakeEmbedder(), FakeJudge())
    assert r["claims"] == len(claims(narrated)) > 0


def test_the_command_says_the_sentences_changed(narrated, tmp_path, monkeypatch, capsys):
    import conscience.db
    from conscience.__main__ import main
    from conscience.ground import ClaimsChanged, checks as checks_module

    def changed(*args, **kw):
        raise ClaimsChanged("the sentences changed while they were being checked")
    monkeypatch.setattr(checks_module, "ground", changed)
    monkeypatch.setattr(llm, "HOST", f"http://127.0.0.1:{closed_port()}")
    monkeypatch.setattr(conscience.db, "MEMORY_DB", tmp_path / "memory.db")
    narrated.commit()
    assert main(["ground"]) == 1
    assert "changed while they were being checked" in capsys.readouterr().err


def test_one_check_reads_the_sentences_twice_and_no_citation_alone(narrated):
    """Once to check them, once to see they did not change before the verdicts
    are kept: never once per citation, nor again for the report."""
    statements = []
    narrated.set_trace_callback(statements.append)
    ground(narrated, FakeEmbedder(), FakeJudge())
    narrated.set_trace_callback(None)
    assert sum("FROM claims" in s and "cited_message_ids" in s for s in statements) == 2
    assert not any("nm.message_id = " in s for s in statements)


def test_an_older_run_that_gives_way_leaves_a_newer_result_whole(narrated):
    """An older run waits on the judge while the sentences change and a newer
    run checks them and finishes. The older one must not keep its verdicts —
    nor prune the newer run's answers from the cache on its way out."""
    from conscience.ground import ClaimsChanged

    class Older(FakeJudge):
        newer_done = False

        def generate(self, system, user, **kw):
            if not Older.newer_done:
                Older.newer_done = True
                narrated.execute("UPDATE claims SET text = 'You and them said something else.'"
                                 " WHERE position = 0")
                ground(narrated, FakeEmbedder(), FakeJudge())       # the newer run
            return super().generate(system, user, **kw)

    with pytest.raises(ClaimsChanged):
        ground(narrated, FakeEmbedder(), Older())
    assert failed(narrated) == set()                      # the newer result stands, whole


def test_messages_edited_while_checking_keep_the_last_calibration(many):
    """The cited messages are edited while the judge is asked: what each
    sentence was shown is unchanged, but none is current now, so every label
    waits. A calibration fitted on them must not be kept."""
    from conscience.ground import ClaimsChanged

    class Edited(FakeJudge):
        def generate(self, system, user, **kw):
            many.execute("UPDATE messages SET text = 'edited after the fact' WHERE id IN"
                         " (SELECT message_id FROM narration_messages)")
            return super().generate(system, user, **kw)

    runs = many.execute("SELECT count(*) FROM ground_runs").fetchone()[0] \
        if many.execute("SELECT 1 FROM sqlite_master WHERE name = 'ground_runs'").fetchone() else 0
    with pytest.raises(ClaimsChanged):
        ground(many, FakeEmbedder(), Edited())
    assert gold.counts(many)["labelled"] == 0
    now = many.execute("SELECT count(*) FROM ground_runs").fetchone()[0] \
        if many.execute("SELECT 1 FROM sqlite_master WHERE name = 'ground_runs'").fetchone() else 0
    assert now == runs


def test_a_label_whose_fingerprint_cannot_be_written_is_not_kept(narrated):
    import sqlite3

    gold.ensure(narrated)
    narrated.execute("CREATE TRIGGER no_evidence BEFORE INSERT ON gold_labels"
                     " BEGIN SELECT RAISE(ABORT, 'disk full'); END")
    with pytest.raises(sqlite3.Error):
        label(narrated, ["y"])
    narrated.execute("DROP TRIGGER no_evidence")
    assert narrated.execute("SELECT count(*) FROM gold_answers").fetchone()[0] == 0
    assert gold.counts(narrated)["labelled"] == 0


def test_a_label_whose_fingerprint_cannot_be_deleted_stays_whole(narrated):
    import sqlite3

    label(narrated, ["y", "y", "y", "y"])
    narrated.execute("CREATE TRIGGER keep_evidence BEFORE DELETE ON gold_labels"
                     " BEGIN SELECT RAISE(ABORT, 'disk full'); END")
    with pytest.raises(sqlite3.Error):
        review(narrated, ["d"])
    narrated.execute("DROP TRIGGER keep_evidence")
    assert narrated.execute("SELECT count(*) FROM gold_labels").fetchone()[0] == 4
    assert gold.counts(narrated)["labelled"] == 4


def test_an_undo_that_cannot_finish_leaves_the_label_it_undid(narrated):
    import io
    import sqlite3

    label(narrated, ["y", "y", "y", "y"])
    narrated.execute("UPDATE messages SET text = 'edited after the fact' WHERE id IN"
                     " (SELECT message_id FROM narration_messages WHERE number = 1)")
    narrate(narrated, FakeLLM())
    steps = ["n", "u"]

    def read(prompt):
        step = steps.pop(0)
        if step == "u":
            narrated.execute("CREATE TRIGGER no_evidence BEFORE INSERT ON gold_labels"
                             " BEGIN SELECT RAISE(ABORT, 'disk full'); END")
        return step

    with pytest.raises(sqlite3.Error):
        gold.session(narrated, read=read, out=io.StringIO())
    narrated.execute("DROP TRIGGER no_evidence")
    given = dict(narrated.execute("SELECT claim_key, label FROM gold_labels"))
    on = {k for (k,) in narrated.execute("SELECT claim_key FROM gold_answers")}
    assert set(given) == on                         # never a label without its fingerprint
    assert "unsupported" in given.values()          # the "n" stands: the undo did not happen


def test_a_label_applies_to_the_claim_showing_its_evidence():
    """Two sentences share a key (the same words, citing the same messages)
    but show different evidence. The owner labelled one; calibration must
    read that one's similarity, not the other's."""
    import sqlite3

    from conscience.ground.evidence import Cited, Claim

    conn = sqlite3.connect(":memory:")
    gold.ensure(conn)
    labelled_one = Claim(1, "group", 0, "S", "k", (Cited(1, "Ada", "dinner", "Sat 3 May 2025"),))
    other = Claim(2, "group", 0, "S", "k", (Cited(1, "someone else", "dinner", "Sat 3 May 2025"),))
    conn.execute("INSERT INTO gold_labels VALUES ('k', 'supported', 't')")
    conn.execute("INSERT INTO gold_answers VALUES ('k', ?, 'supported', 't')",
                 (judges.evidence_hash(labelled_one),))
    found = [other, labelled_one]
    assert gold.matching(conn, found) == {(1, "group", 0): "supported"}
    rows = checks.labelled(found, [0.1, 0.9], {}, gold.matching(conn, found))
    assert [(r.key, r.similarity) for r in rows] == [("k", 0.9)]


def _as_before_fingerprints(conn):
    """A database from before this change: no shown lines kept, no fingerprints."""
    conn.execute("UPDATE narration_messages SET speaker = NULL, text = NULL, day = NULL")
    conn.execute("DELETE FROM gold_answers")


def test_an_old_label_on_since_edited_messages_comes_up_again(narrated):
    """Labelled, then a cited message edited, all before fingerprints: what
    the label was given on cannot be shown, so it is asked again rather than
    tied to the edited text."""
    label(narrated, ["y", "y", "n", "n"])
    _as_before_fingerprints(narrated)
    narrated.execute("UPDATE messages SET text = 'edited after the fact' WHERE id IN"
                     " (SELECT message_id FROM narration_messages WHERE number = 1)")
    ground(narrated, FakeEmbedder())
    n = gold.counts(narrated)
    assert n["review"] > 0 and n["labelled"] == 4 - n["review"]
    tied = {k for (k,) in narrated.execute("SELECT claim_key FROM gold_answers")}
    assert not tied & set(gold.sort(narrated)["review"])


def test_an_old_label_on_unchanged_messages_is_kept(narrated):
    label(narrated, ["y", "y", "n", "n"])
    _as_before_fingerprints(narrated)
    ground(narrated, FakeEmbedder())
    assert gold.counts(narrated)["labelled"] == 4
    assert narrated.execute("SELECT count(*) FROM gold_answers").fetchone()[0] == 4


def test_an_old_label_older_than_its_narration_comes_up_again(narrated):
    """Narrated again after the label (a new model, say): the label was given
    on an earlier narration, which nothing kept, so it cannot be vouched for."""
    label(narrated, ["y", "y", "n", "n"])
    _as_before_fingerprints(narrated)
    narrated.execute("UPDATE gold_labels SET labelled_at = '2000-01-01T00:00:00Z'")
    assert gold.counts(narrated)["review"] == 4


def test_the_command_reads_the_sentences_three_times_and_no_citation_alone(
        narrated, tmp_path, monkeypatch):
    """`conscience ground` on an older database (no shown lines kept): twice to
    check (before and after asking), once to verify — never per citation."""
    import conscience.db
    from conscience.__main__ import main

    label(narrated, ["y", "y", "n", "n"])
    _as_before_fingerprints(narrated)
    narrated.commit()
    statements = []
    real = conscience.db.open_memory

    def traced(*args, **kw):
        conn = real(*args, **kw)
        conn.set_trace_callback(statements.append)
        return conn
    monkeypatch.setattr(conscience.db, "open_memory", traced)
    monkeypatch.setattr(conscience.db, "MEMORY_DB", tmp_path / "memory.db")
    monkeypatch.setattr(llm, "HOST", f"http://127.0.0.1:{closed_port()}")
    import conscience.retrieve.embed as embed
    monkeypatch.setattr(embed, "Embedder", FakeEmbedder)
    assert main(["ground"]) in (0, 1)
    loads = sum("FROM claims" in s and "cited_message_ids" in s for s in statements)
    lookups = sum("wm.message_id = " in s or "nm.message_id = " in s for s in statements)
    assert (loads, lookups) == (3, 0)


# --- one key, two evidences --------------------------------------------------------------

def _twins(conn, differ=True):
    """A second narration from the same picks, for another person's group chat:
    the scripted model writes the same sentences citing the same messages, so
    each shares its key with the first, but a group chat names the speakers
    differently. Returns (first, second) for one such key. With everyone
    named (differ=False), both show the same evidence."""
    if not differ:
        conn.execute("UPDATE persons SET name = 'Person ' || id")
    from collections import defaultdict

    (pid,) = conn.execute("SELECT person_id FROM narrations WHERE chat_kind = 'group'"
                          " LIMIT 1").fetchone()
    (other,) = conn.execute(
        "SELECT person_id FROM relationships WHERE chat_kind = 'group' AND person_id NOT IN"
        " (SELECT person_id FROM selections WHERE chat_kind = 'group') LIMIT 1").fetchone()
    conn.execute("INSERT INTO selections (person_id, chat_kind, rank, window_id, picked_for,"
                 " anchors, relevance, max_similarity) SELECT ?, 'group', rank, window_id,"
                 " picked_for, anchors, relevance, max_similarity FROM selections"
                 " WHERE person_id = ? AND chat_kind = 'group'", (other, pid))
    narrate(conn, FakeLLM())
    by = defaultdict(list)
    for c in claims(conn):
        by[c.key].append(c)
    pairs = [v for v in by.values() if len(v) == 2
             and (judges.evidence_hash(v[0]) != judges.evidence_hash(v[1])) == differ]
    assert pairs, "the fixture should give one key two showings, or one shown twice"
    return tuple(pairs[0])


def _give_on(conn, claim, answer):
    gold.ensure(conn)
    conn.execute("INSERT OR REPLACE INTO gold_labels VALUES (?, ?, '2999-01-01T00:00:00Z')",
                 (claim.key, answer))
    conn.execute("INSERT OR REPLACE INTO gold_answers VALUES (?, ?, ?, '2999-01-01T00:00:00Z')",
                 (claim.key, judges.evidence_hash(claim), answer))


def test_an_old_label_two_evidences_could_answer_for_comes_up_again(narrated):
    first, second = _twins(narrated)
    _give_on(narrated, first, "supported")
    narrated.execute("DELETE FROM gold_answers")           # from before fingerprints
    assert first.key in gold.sort(narrated)["review"]
    gold.record(narrated, claims(narrated))
    assert narrated.execute("SELECT count(*) FROM gold_answers WHERE claim_key = ?",
                            (first.key,)).fetchone()[0] == 0


def test_reviewing_a_label_shows_and_keeps_the_sentence_it_was_given_on(narrated):
    first, second = _twins(narrated)
    _give_on(narrated, second, "supported")
    done, out = review(narrated, ["n"] + ["k"] * 20)
    assert second.shown("    ") in out and first.shown("    ") not in out
    assert narrated.execute("SELECT evidence_hash FROM gold_answers WHERE claim_key = ?",
                            (second.key,)).fetchone()[0] == judges.evidence_hash(second)


def test_labels_changed_after_the_fit_keep_the_last_calibration(many, monkeypatch):
    """Another connection deletes the labels after ground fitted to them and
    before it keeps the result: that fit is to labels that are gone."""
    import sqlite3

    from conscience.ground import ClaimsChanged

    path = many.execute("PRAGMA database_list").fetchone()[2]
    real = calibrate.fit

    def fit_then_unlabel(rows, *a, **kw):
        fitted = real(rows, *a, **kw)
        other = sqlite3.connect(path)
        other.execute("DELETE FROM gold_labels")
        other.execute("DELETE FROM gold_answers")
        other.commit()
        other.close()
        return fitted
    many.commit()
    monkeypatch.setattr(calibrate, "fit", fit_then_unlabel)
    before = many.execute("SELECT count(*) FROM sqlite_master WHERE name = 'ground_runs'"
                          ).fetchone()[0]
    with pytest.raises(ClaimsChanged):
        ground(many, FakeEmbedder(), FakeJudge())
    assert many.execute("SELECT count(*) FROM sqlite_master WHERE name = 'ground_runs'"
                        ).fetchone()[0] == before


def test_a_label_restored_then_removed_around_the_fit_keeps_the_last_calibration(many, monkeypatch):
    """One label is gone when ground starts, comes back just before the fit
    reads the labels, and is gone again before the result is kept: the tables
    look as they did at the start, but the fit used a label that is gone."""
    import sqlite3

    from conscience.ground import ClaimsChanged

    path = many.execute("PRAGMA database_list").fetchone()[2]
    (key, answer, at) = many.execute("SELECT * FROM gold_labels LIMIT 1").fetchone()
    (hash_,) = many.execute("SELECT evidence_hash FROM gold_answers WHERE claim_key = ?",
                            (key,)).fetchone()

    def other(*statements):
        conn = sqlite3.connect(path)
        for sql, args in statements:
            conn.execute(sql, args)
        conn.commit()
        conn.close()

    def gone():
        other(("DELETE FROM gold_labels WHERE claim_key = ?", (key,)),
              ("DELETE FROM gold_answers WHERE claim_key = ?", (key,)))

    def back():
        other(("INSERT INTO gold_labels VALUES (?, ?, ?)", (key, answer, at)),
              ("INSERT INTO gold_answers VALUES (?, ?, ?, ?)", (key, hash_, answer, at)))
    gone()
    many.commit()
    real_matching, real_fit, calls = gold.matching, calibrate.fit, []

    def matching(conn, found=None):
        if not calls:
            calls.append(1)
            back()                                       # just before the fit reads them
        return real_matching(conn, found)

    def fit(rows, *a, **kw):
        fitted = real_fit(rows, *a, **kw)
        gone()                                           # and gone before the result is kept
        return fitted
    monkeypatch.setattr(gold, "matching", matching)
    monkeypatch.setattr(calibrate, "fit", fit)
    with pytest.raises(ClaimsChanged):
        ground(many, FakeEmbedder(), FakeJudge())


def test_both_showings_of_one_sentence_are_asked_and_kept_apart(narrated):
    """The same words citing the same messages, shown two ways: labelling one
    does not label the other. --label asks the second rather than saying all
    is labelled, and each keeps its own answer."""
    first, second = _twins(narrated)
    label(narrated, ["y"] * len(gold.pending(narrated)))      # every sentence as it stands
    narrated.execute("DELETE FROM gold_answers WHERE claim_key = ? AND evidence_hash = ?",
                     (second.key, judges.evidence_hash(second)))
    assert [(c.key, judges.evidence_hash(c)) for c in gold.pending(narrated)] == [
        (second.key, judges.evidence_hash(second))]
    added, out = label(narrated, ["n"])
    assert added == 1 and "Every one of the" not in out
    assert "with its messages shown differently" in out
    mine = gold.matching(narrated)
    at = lambda c: (c.person_id, c.chat_kind, c.position)  # noqa: E731
    assert (mine[at(first)], mine[at(second)]) == ("supported", "unsupported")
    assert gold.pending(narrated) == []
    _, out = label(narrated, [])
    assert "Every one of the" in out


def test_both_showings_count_in_calibration_and_trials(narrated):
    """Each showing is its own answer: calibration and the judge trials keep
    both (the owner's only "not shown", here), and both fall on the same side
    of the calibration split, which goes by the words and sources."""
    first, second = _twins(narrated)
    label(narrated, ["y"] * len(gold.pending(narrated)))
    _give_on(narrated, second, "unsupported")
    found = claims(narrated)
    rows = checks.labelled(found, [0.5] * len(found), {}, gold.matching(narrated, found))
    units = {(c.key, judges.evidence_hash(c)) for c in found}
    assert len(rows) == len(units)
    assert sorted(r.label for r in rows if r.key == first.key) == ["supported", "unsupported"]
    sample = trial.sample(narrated)
    assert {(c.key, judges.evidence_hash(c)) for c in sample} == units
    assert "unsupported" in {gold.matching(narrated)[(c.person_id, c.chat_kind, c.position)]
                             for c in sample}


def test_one_answer_for_a_sentence_shown_alike_twice_counts_both(narrated):
    """Two sentences show the same evidence: one answer labels both, and the
    session says so in its count."""
    _twins(narrated, differ=False)
    found = claims(narrated)
    added, out = label(narrated, ["y"] * len(gold.pending(narrated)))
    assert added < len(found)                               # fewer answers than sentences
    assert f"{len(found)} of {len(found)} sentences labelled in all" in out


def test_two_runs_filing_the_same_old_label_store_it_once(narrated, monkeypatch):
    """Two `ground` runs read the same label from before fingerprints; the
    other files it first. This one must find it filed, not fail on it, and
    both runs go on to their usual checks (#16)."""
    from conscience.db import open_memory

    label(narrated, ["y", "y", "n", "n"])
    _as_before_fingerprints(narrated)
    narrated.commit()
    path = narrated.execute("PRAGMA database_list").fetchone()[2]
    real, done = gold._vouched, []

    def then_the_other_run(conn, found, old):
        vouched = real(conn, found, old)
        if not done:                               # between reading and filing
            done.append(1)
            other = open_memory(path)
            ground(other, FakeEmbedder())          # the other run, start to finish
            other.close()
        return vouched
    monkeypatch.setattr(gold, "_vouched", then_the_other_run)
    ground(narrated, FakeEmbedder())               # must not fail on the label filed meanwhile
    assert narrated.execute("SELECT count(*) FROM gold_answers").fetchone()[0] == 4
    assert gold.counts(narrated)["labelled"] == 4
