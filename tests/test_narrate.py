"""M6: the prompt, the parser, and the rule that nothing uncited is ever kept."""

import pytest

from memgraph.narrate.parse import MALFORMED, PREAMBLE, UNCITED, UNKNOWN, Sentence, parse
from memgraph.narrate.prompt import MAX_CHARS, PROMPT_VERSION, VERSIONS, build, wording_hash
from memgraph.retrieve.select import build_selections
from tests.fixtures.story import ADA, BOB, FAKE, story  # noqa: F401  (story is a fixture)


# --- the parser ------------------------------------------------------------------

def reasons(output, shown=10):
    return [r.reason for r in parse(output, shown)[1]]


def test_a_cited_sentence_is_kept_with_its_numbers():
    accepted, rejected = parse("You and Ada planned a trip to the lake. [3, 5]", 10)
    assert accepted == [Sentence("You and Ada planned a trip to the lake.", (3, 5))]
    assert rejected == []


def test_numbers_are_read_however_they_are_spaced_and_kept_once():
    accepted, _ = parse("You met for dinner twice. [ 7,2 ,7]", 10)
    assert accepted[0].numbers == (2, 7)


def test_a_full_stop_after_the_citation_is_tolerated():
    accepted, _ = parse("You talked about the move. [4].", 10)
    assert accepted[0].text == "You talked about the move."


@pytest.mark.parametrize("marker", ["- ", "* ", "• ", "1. ", "2) "])
def test_a_bullet_or_list_number_is_layout_not_a_claim(marker):
    accepted, _ = parse(f"{marker}You planned the trip together. [1]", 10)
    assert accepted[0].text == "You planned the trip together."


def test_a_sentence_without_a_citation_is_rejected_not_repaired():
    assert reasons("You clearly grew closer over the summer.") == [UNCITED]


def test_a_heading_is_told_apart_from_an_uncited_claim():
    assert reasons("Here is the summary:") == [PREAMBLE]


@pytest.mark.parametrize("line", [
    "You met in March. [0]",            # numbering starts at 1
    "You met in March. [11]",           # only 10 were shown
    "You met in March. [2, 11]",        # one bad number sinks the sentence
])
def test_citing_a_number_that_was_not_shown_rejects_the_whole_sentence(line):
    assert reasons(line) == [UNKNOWN]


@pytest.mark.parametrize("line", [
    "You met [1] and talked for hours. [2]",    # a citation inside the sentence
    "You met and talked. [1] [2]",              # two groups
    "You met and talked. [one]",                # not numbers
    "You met and talked. []",                   # empty
    "[3] you: see you at the lake",             # a copied input line
    "Yes indeed. [3]",                          # not a statement
    "You met and talked. [1",                   # cut off mid-citation
])
def test_anything_but_one_citation_ending_a_statement_is_malformed(line):
    assert reasons(line) == [MALFORMED]


def test_every_line_is_accounted_for_in_order():
    output = "Summary:\n\nYou planned a trip together. [1]\nYou argued about money.\n" \
             "You moved in March last year. [99]\nYou went to the lake together. [2, 3]\n"
    accepted, rejected = parse(output, 10)
    assert [s.numbers for s in accepted] == [(1,), (2, 3)]
    assert [r.reason for r in rejected] == [PREAMBLE, UNCITED, UNKNOWN]


# --- the prompt ------------------------------------------------------------------

def test_the_wording_cannot_change_without_a_new_version():
    """M7's numbers are attributed to a prompt version. If the text could drift
    under a version, they would be attributed to nothing."""
    assert VERSIONS[PROMPT_VERSION] == wording_hash(), (
        "The prompt's wording changed: add a new version to VERSIONS and use it.")


def test_every_recorded_version_has_a_distinct_hash():
    assert len(set(VERSIONS.values())) == len(VERSIONS)


def test_messages_are_numbered_from_one_in_the_order_they_happened(story):
    build_selections(story, model_id=FAKE)
    ada = person(story, ADA)
    p = build(story, ada, "direct")
    assert p.shown == len(p.message_ids) > 0
    times = [story.execute("SELECT ts_unix FROM messages WHERE id = ?", (m,)).fetchone()[0]
             for m in p.message_ids]
    assert times == sorted(times)
    for n, message_id in enumerate(p.message_ids, 1):
        text = story.execute("SELECT text FROM messages WHERE id = ?", (message_id,)).fetchone()[0]
        assert f"[{n}] " in p.user and text in p.user
    picked = {m for (m,) in story.execute(
        "SELECT wm.message_id FROM selections s JOIN window_messages wm ON wm.window_id = s.window_id"
        " WHERE s.person_id = ? AND s.chat_kind = 'direct'", (ada,))}
    assert set(p.message_ids) == picked


def test_the_prompt_holds_messages_and_nothing_derived_from_them(story):
    """No shape, no moment labels: every fact the model sees is a message."""
    build_selections(story, model_id=FAKE)
    p = build(story, person(story, ADA), "direct")
    for derived in ("faded", "went quiet", "busiest", "earliest", "changepoint", "shape"):
        assert derived not in p.user.lower()


def test_speakers_are_you_them_and_named_others(story):
    build_selections(story, model_id=FAKE)
    direct = build(story, person(story, ADA), "direct").user
    assert "] you: " in direct and "] them: " in direct      # Ada has no contact name
    group = build(story, person(story, BOB), "group").user
    assert "group chat" in group and "] them: " in group and "] you: " in group


def test_a_long_message_is_cut_and_says_so(story):
    build_selections(story, model_id=FAKE)
    ada = person(story, ADA)
    first = build(story, ada, "direct").message_ids[0]
    story.execute("UPDATE messages SET text = ? WHERE id = ?", ("word " * 200, first))
    line = next(l for l in build(story, ada, "direct").user.splitlines() if l.startswith("[1] "))
    assert line.endswith("…") and len(line.split(": ", 1)[1]) == MAX_CHARS


def test_what_was_asked_decides_the_digest(story):
    build_selections(story, model_id=FAKE)
    ada = person(story, ADA)
    before = build(story, ada, "direct").digest
    assert build(story, ada, "direct").digest == before
    story.execute("UPDATE messages SET text = 'changed' WHERE id = ?",
                  (build(story, ada, "direct").message_ids[0],))
    assert build(story, ada, "direct").digest != before


def test_a_relationship_with_nothing_selected_has_no_prompt(story):
    build_selections(story, model_id=FAKE)
    assert build(story, person(story, ADA), "group") is None      # too few to have a shape


def person(conn, raw):
    return conn.execute("SELECT person_id FROM person_handles WHERE key = ?",
                        (f"tel:{raw}",)).fetchone()[0]
