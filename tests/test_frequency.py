"""M4.1: weekly series, zero-filled, with the weeks that have nothing in them."""

import sqlite3
from datetime import datetime, timezone

import pytest

from memgraph.resolve.contacts import load_contacts
from memgraph.resolve.handles import resolve_handles
from memgraph.resolve.people import build_people
from memgraph.signal.frequency import (
    MIN_ACTIVE_WEEKS, MIN_MESSAGES, WEEK, build_series, exclusion, week_origin,
)
from tests.fixtures.memdb import add_chat, add_handle, add_lost_sent, add_message, memory_db

ADA, BOB, ME = "+16135550123", "+16135550124", "+16135550199"
MONDAY = int(datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp())   # a Monday


@pytest.fixture
def mem(tmp_path):
    conn = memory_db(tmp_path / "memory.db")
    add_handle(conn, ME, is_self=1)
    add_handle(conn, ADA)
    return conn


def built(conn):
    resolve_handles(conn, default_region="CA")
    load_contacts(conn, [], region="CA")
    build_people(conn)
    return build_series(conn)


def weekly(conn, raw, kind="direct"):
    return [r[0] for r in conn.execute(
        "SELECT w.messages FROM relationship_weeks w"
        " JOIN person_handles ph ON ph.person_id = w.person_id"
        " WHERE ph.key = ? AND w.chat_kind = ? ORDER BY w.week", (f"tel:{raw}", kind))]


def relationship(conn, raw, kind="direct"):
    conn.row_factory = sqlite3.Row
    return conn.execute(
        "SELECT r.* FROM relationships r JOIN person_handles ph ON ph.person_id = r.person_id"
        " WHERE ph.key = ? AND r.chat_kind = ?", (f"tel:{raw}", kind)).fetchone()


def chat(conn, raw, weeks, per_week=5, *, kind="direct", chat_id=None, from_me=0):
    """`per_week` messages in each of the given week offsets."""
    for w in weeks:
        for i in range(per_week):
            add_message(conn, sender=None if from_me else raw,
                        counterpart=raw if kind == "direct" else None,
                        chat_kind=kind, chat_id=chat_id, from_me=from_me,
                        ts=MONDAY + w * WEEK + i * 3600)


# --- week boundaries ------------------------------------------------------------

def test_a_week_starts_on_monday_so_dates_mean_something():
    wednesday = MONDAY + 2 * 86_400
    assert week_origin(wednesday) == MONDAY
    assert week_origin(MONDAY) == MONDAY
    assert week_origin(MONDAY + WEEK) == MONDAY + WEEK


# --- the gate -------------------------------------------------------------------

def test_a_quiet_acquaintance_has_no_pace_to_read():
    assert exclusion("direct", MIN_MESSAGES - 1, 40) == "too_few_messages"


def test_a_burst_is_not_a_shape():
    """50 messages in a fortnight is one event, not a relationship's pace."""
    assert exclusion("direct", 500, MIN_ACTIVE_WEEKS - 1) == "too_short_a_burst"


def test_a_long_steady_correspondence_qualifies():
    assert exclusion("direct", MIN_MESSAGES, MIN_ACTIVE_WEEKS) is None


def test_everyone_gets_a_row_saying_why_they_are_out(mem):
    """A relationship excluded for the wrong reason is invisible otherwise."""
    chat(mem, ADA, range(3))
    built(mem)
    row = relationship(mem, ADA)
    assert row["eligible"] == 0 and row["excluded_for"] == "too_few_messages"
    assert weekly(mem, ADA) == [], "no series for a relationship with no shape"


# --- the zeros are the signal ---------------------------------------------------

def test_the_series_spans_the_whole_corpus_not_just_the_busy_part(mem):
    """A relationship that stopped looks like one still going, if you only
    count the weeks that have messages in them."""
    chat(mem, ADA, range(MIN_ACTIVE_WEEKS), per_week=5)
    add_message(mem, sender=ADA, counterpart=ADA, ts=MONDAY + 80 * WEEK)  # a lone late message
    built(mem)
    series = weekly(mem, ADA)
    assert len(series) == 81, "every week from the first message to the last"
    assert series[:MIN_ACTIVE_WEEKS] == [5] * MIN_ACTIVE_WEEKS
    assert set(series[MIN_ACTIVE_WEEKS:80]) == {0}, "the gap is written down"
    assert series[80] == 1


def test_every_eligible_series_covers_the_same_weeks(mem):
    """Two people compared over different spans cannot be compared at all."""
    add_handle(mem, BOB)
    chat(mem, ADA, range(MIN_ACTIVE_WEEKS), per_week=5)
    chat(mem, BOB, range(40, 40 + MIN_ACTIVE_WEEKS), per_week=5)
    built(mem)
    assert len(weekly(mem, ADA)) == len(weekly(mem, BOB))


def test_the_corpus_span_comes_from_every_message_not_just_eligible_ones(mem):
    add_handle(mem, BOB)
    chat(mem, ADA, range(MIN_ACTIVE_WEEKS), per_week=5)
    add_message(mem, sender=BOB, counterpart=BOB, ts=MONDAY + 100 * WEEK)  # ineligible, but late
    built(mem)
    assert len(weekly(mem, ADA)) == 101


# --- direct and group stay apart ------------------------------------------------

def test_direct_and_group_are_separate_series(mem):
    """Summing them would let a busy group make an acquaintance look close."""
    group = add_chat(mem, [ADA])
    chat(mem, ADA, range(MIN_ACTIVE_WEEKS), per_week=5)
    chat(mem, ADA, range(MIN_ACTIVE_WEEKS), per_week=5, kind="group", chat_id=group)
    built(mem)
    assert relationship(mem, ADA, "direct")["messages"] == 5 * MIN_ACTIVE_WEEKS
    assert relationship(mem, ADA, "group")["messages"] == 5 * MIN_ACTIVE_WEEKS
    assert weekly(mem, ADA, "direct") == weekly(mem, ADA, "group")


def test_a_group_series_has_no_direction_rather_than_a_lost_one(mem):
    """NULL and 0 mean different things: not applicable, versus applied and lost."""
    group = add_chat(mem, [ADA])
    chat(mem, ADA, range(MIN_ACTIVE_WEEKS), per_week=5, kind="group", chat_id=group)
    built(mem)
    assert relationship(mem, ADA, "group")["direction_known"] is None


# --- what M2 lost ---------------------------------------------------------------

def test_a_relationship_missing_your_side_keeps_its_volume_and_loses_its_direction(mem):
    chat(mem, ADA, range(MIN_ACTIVE_WEEKS), per_week=5)
    add_lost_sent(mem, ts=MONDAY + 3600)
    report = built(mem)
    row = relationship(mem, ADA)
    assert row["eligible"] == 1 and row["messages"] == 5 * MIN_ACTIVE_WEEKS
    assert row["direction_known"] == 0
    assert report["direction_unusable"] == 1


def test_a_two_way_conversation_keeps_its_direction(mem):
    chat(mem, ADA, range(MIN_ACTIVE_WEEKS), per_week=5)
    chat(mem, ADA, [1], per_week=2, from_me=1)
    built(mem)
    row = relationship(mem, ADA)
    assert row["direction_known"] == 1 and row["from_me"] == 2


# --- rebuilding -----------------------------------------------------------------

def test_only_real_people_get_a_relationship_shape(mem):
    """M2.5 keeps services out of relationships, and you are not a
    correspondent of your own. Both would otherwise clear the volume gate."""
    add_handle(mem, "262966")                                    # a short code
    chat(mem, "262966", range(MIN_ACTIVE_WEEKS), per_week=5)
    chat(mem, ADA, range(MIN_ACTIVE_WEEKS), per_week=5)
    built(mem)
    kinds = {r[0]: r[1] for r in mem.execute(
        "SELECT p.kind, count(*) FROM relationships r JOIN persons p ON p.id = r.person_id"
        " GROUP BY p.kind")}
    assert kinds == {"person": 1}, "an organization or the owner reached the series"
    assert mem.execute("SELECT count(*) FROM relationships r JOIN persons p"
                       " ON p.id = r.person_id WHERE p.is_self = 1").fetchone()[0] == 0


def test_rebuilding_replaces_rather_than_accumulates(mem):
    chat(mem, ADA, range(MIN_ACTIVE_WEEKS), per_week=5)
    first = built(mem)
    second = build_series(mem)
    assert first == second
    assert mem.execute("SELECT count(*) FROM relationships").fetchone()[0] == second[
        "relationships"]


def test_an_empty_corpus_is_not_an_error(mem):
    report = built(mem)
    assert report["relationships"] == 0 and report["corpus_weeks"] == 0


def test_resolving_again_is_not_blocked_by_the_series(mem):
    """`relationships` holds a foreign key into `persons`, the same way the
    graph does. Without a teardown order, every M2 step fails outright."""
    chat(mem, ADA, range(MIN_ACTIVE_WEEKS), per_week=5)
    built(mem)
    resolve_handles(mem, default_region="CA")
    load_contacts(mem, [], region="CA")
    build_people(mem)   # must not raise FOREIGN KEY constraint failed
    assert not mem.execute(
        "SELECT 1 FROM sqlite_master WHERE name = 'relationships'").fetchone()
