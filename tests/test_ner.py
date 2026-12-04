"""M3.2: most of what a news-trained model finds in text messages is not a place."""

import pytest

from conscience.graph.ner import (
    MIN_MENTIONS, Candidate, contact_names, extract, extract_places, load_model,
    normalize, rejection,
)
from conscience.resolve.contacts import load_contacts
from conscience.resolve.handles import resolve_handles
from conscience.resolve.people import build_people
from tests.fixtures.memdb import T0, add_handle, add_message, memory_db

ADA = "+16135550123"


@pytest.fixture(scope="session")
def nlp():
    """One model for the whole session: loading it costs more than using it."""
    return load_model()


@pytest.fixture
def mem(tmp_path):
    conn = memory_db(tmp_path / "memory.db")
    add_handle(conn, ADA)
    return conn


def places(conn, nlp):
    """Extraction reads who each message was with, so M2 has to have run."""
    resolve_handles(conn, default_region="CA")
    load_contacts(conn, [], region="CA")
    build_people(conn)
    return extract_places(conn, nlp=nlp)


def candidate(name, *, mentions=MIN_MENTIONS, capitalized=1, person=0, other=0,
              prepositional=1, occurrences=0):
    """A candidate that would survive, so each test breaks exactly one thing."""
    c = Candidate(name)
    c.labels["GPE"] = mentions
    c.mentions = mentions
    c.capitalized = capitalized
    c.prepositional = prepositional
    c.occurrences = occurrences
    c.messages = set(range(mentions))
    if person:
        c.other_labels["PERSON"] = person
    if other:
        c.other_labels["ORG"] = other
    c.seen(T0)
    return c


# --- one spelling per place ----------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    ("Toronto", "toronto"),
    ("  toronto ", "toronto"),
    ("Toronto.", "toronto"),
    ("New  York", "new york"),
    ("'Vancouver'", "vancouver"),
])
def test_one_spelling_per_place(raw, expected):
    assert normalize(raw) == expected


# --- the filter ----------------------------------------------------------------

def test_a_place_mentioned_often_and_capitalized_survives():
    assert rejection(candidate("toronto")) is None


def test_a_single_mention_is_not_a_place():
    """One typo, one autocorrect, one joke — none of them is a location."""
    assert rejection(candidate("dorrento", mentions=1)) == "too_rare"


def test_a_word_never_written_with_a_capital_is_not_a_place():
    """Capitalisation is the signal the model itself leans on hardest."""
    assert rejection(candidate("yeah", mentions=9, capitalized=0)) == "never_capitalized"


def test_a_two_letter_string_is_not_a_place_unless_it_is_a_known_one():
    assert rejection(candidate("hi", mentions=9)) == "too_short"
    assert rejection(candidate("ny", mentions=9)) is None


def test_a_number_is_not_a_place():
    assert rejection(candidate("2019", mentions=9)) == "numeric"


def test_a_word_never_used_as_somewhere_you_go_is_not_a_place():
    """The rule that separates a first name the model misread from a country.

    "in Toronto" and "at the airport" put a noun in a location. "angelica said"
    and "tell jordan" never read that way, however often they are capitalized.
    """
    assert rejection(candidate("angelica", mentions=9, prepositional=0)) == "no_place_context"


def test_someone_in_your_address_book_is_not_a_place():
    """The model has no idea who you know; Contacts does."""
    known = frozenset({"jordan", "angelica"})
    assert rejection(candidate("jordan"), known) == "a_contact_name"
    assert rejection(candidate("toronto"), known) is None


def test_a_contact_name_is_matched_word_by_word():
    known = frozenset({"jordan"})
    assert rejection(candidate("jordan valley", mentions=9), known) == "a_contact_name"


def test_an_ordinary_english_word_is_not_a_place():
    """'us' is a pronoun written 112 times here and called a country 6 times."""
    assert rejection(candidate("us", mentions=6, occurrences=112)) == "common_word"


def test_a_word_mostly_used_as_something_else_is_not_a_place():
    """Slang no stop list knows: written 82 times, called a place 13 of them."""
    assert rejection(candidate("abc", mentions=13, occurrences=82)) == "common_word"


def test_a_word_almost_always_used_as_a_place_survives():
    assert rejection(candidate("toronto", mentions=9, occurrences=10)) is None


def test_a_multi_word_place_is_not_judged_on_frequency():
    """Single-token counts cannot see "new york", so the test abstains."""
    assert rejection(candidate("new york", mentions=3, occurrences=0)) is None


def test_contact_names_come_from_the_address_book(mem, nlp):
    add_message(mem, sender=ADA, counterpart=ADA, text="hi", ts=T0)
    places(mem, nlp)
    mem.execute("UPDATE persons SET name = 'Jordan Ali'")
    assert {"jordan", "ali"} <= contact_names(mem)


def test_contact_names_are_absent_before_m2_has_run(tmp_path):
    """Extraction must not require a resolution that has not happened yet."""
    assert contact_names(memory_db(tmp_path / "early.db")) == frozenset()


def test_a_string_the_model_calls_a_person_more_often_is_a_name():
    assert rejection(candidate("jordan", mentions=3, person=9)) == "mostly_a_person"


def test_a_string_with_more_other_labels_than_place_labels_is_ambiguous():
    assert rejection(candidate("amazon", mentions=3, other=5)) == "ambiguous"


def test_the_reported_reason_is_the_most_conclusive_one():
    """A one-mention lowercase two-letter string has three problems; naming the
    cheapest one first keeps the report stable as thresholds move."""
    assert rejection(candidate("ok", mentions=1, capitalized=0)) == "too_short"


# --- against the real model ----------------------------------------------------

def test_a_city_in_ordinary_writing_is_found(nlp):
    rows = [(i, "see you in Toronto on friday", T0 + i, 1) for i in range(3)]
    found = extract(rows, nlp=nlp)
    assert "toronto" in found
    assert found["toronto"].mentions == 3 and found["toronto"].capitalized == 3


def test_a_persons_name_is_not_a_place(nlp):
    """The corpus is full of names. Every one that leaked in would become a
    location someone supposedly went to."""
    rows = [(i, "Michael is coming too", T0 + i, 1) for i in range(5)]
    assert "michael" not in extract(rows, nlp=nlp)


def test_a_company_is_not_a_place(nlp):
    """ORG is excluded on purpose: it catches every brand and app mentioned."""
    rows = [(i, "she works at Microsoft now", T0 + i, 1) for i in range(5)]
    assert "microsoft" not in extract(rows, nlp=nlp)


def test_chat_filler_does_not_become_a_place(nlp):
    rows = [(i, t, T0 + i, 1) for i, t in enumerate(
        ["lol ok", "yeah sure", "omg no", "haha same", "k", "np thx"])]
    assert extract(rows, nlp=nlp) == {} or all(
        rejection(c) for c in extract(rows, nlp=nlp).values())


def test_evidence_points_back_at_the_messages(nlp, mem):
    ids = [add_message(mem, sender=ADA, counterpart=ADA, ts=T0 + i,
                       text="flying to Vancouver tomorrow") for i in range(3)]
    places(mem, nlp)
    row = mem.execute("SELECT kept, messages FROM place_candidates"
                      " WHERE name = 'vancouver'").fetchone()
    assert row is not None, "a city named three times should be a candidate"
    assert tuple(row) == (1, 3)
    named = [r[0] for r in mem.execute(
        "SELECT message_id FROM place_mentions WHERE name = 'vancouver' ORDER BY message_id")]
    assert named == ids, "every message, not a sample — M3.3 attributes each one"


def test_rejected_candidates_are_kept_with_their_reason(nlp, mem):
    """A filter you cannot inspect is a filter you cannot tune."""
    add_message(mem, sender=ADA, counterpart=ADA, text="landed in Reykjavik", ts=T0)
    report = places(mem, nlp)
    kept, why = mem.execute("SELECT kept, rejected_for FROM place_candidates"
                            " WHERE name = 'reykjavik'").fetchone()
    assert (kept, why) == (0, "too_rare")
    assert report["rejected"]["too_rare"] == 1 and report["kept"] == 0


def test_re_extracting_replaces_rather_than_accumulates(nlp, mem):
    for i in range(3):
        add_message(mem, sender=ADA, counterpart=ADA, ts=T0 + i, text="back in Toronto")
    first = places(mem, nlp)
    second = places(mem, nlp)
    assert first == second
    assert mem.execute("SELECT count(*) FROM place_candidates"
                       " WHERE name = 'toronto'").fetchone()[0] == 1


def test_a_message_without_text_is_skipped(nlp, mem):
    add_message(mem, sender=ADA, counterpart=ADA, text=None, ts=T0)
    add_message(mem, sender=ADA, counterpart=ADA, text="", ts=T0 + 1)
    assert places(mem, nlp)["texts_read"] == 0


def test_the_model_runs_with_networking_blocked(nlp):
    """conftest blocks outbound connections for every test; loading a model
    that reached for the network would fail here rather than in the field."""
    assert extract([(1, "meet me in Toronto", T0, None)], nlp=nlp)
