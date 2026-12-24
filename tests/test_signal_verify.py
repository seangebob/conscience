"""M4.3: each check fires on the problem it names; the views say what they should."""

import io
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from conscience.resolve.contacts import load_contacts
from conscience.resolve.handles import resolve_handles
from conscience.resolve.people import build_people
from conscience.signal import verify
from conscience.signal.display import markers, show_list, show_person, snippet, sparkline
from conscience.signal.frequency import WEEK, build_series
from conscience.signal.shapes import build_shapes
from tests.fixtures.memdb import add_handle, add_lost_sent, add_message, memory_db

ADA, BOB, ME = "+16135550123", "+16135550124", "+16135550199"
MONDAY = int(datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp())


@pytest.fixture
def mem(tmp_path):
    conn = memory_db(tmp_path / "memory.db")
    add_handle(conn, ME, is_self=1)
    add_handle(conn, ADA)
    add_handle(conn, BOB)
    return conn


def talk(conn, raw, weeks, per_week=4, text="see you soon"):
    return [add_message(conn, sender=raw, counterpart=raw, text=text,
                        ts=MONDAY + w * WEEK + i * 3600) for w in weeks for i in range(per_week)]


def shaped(conn, name=None):
    resolve_handles(conn, default_region="CA")
    load_contacts(conn, [], region="CA")
    build_people(conn)
    if name:
        conn.execute("UPDATE persons SET name = ? WHERE id = (SELECT person_id FROM"
                     " person_handles WHERE key = ?)", (name, f"tel:{ADA}"))
    build_series(conn)
    return build_shapes(conn)


def findings(conn):
    return {f.name: f for f in verify.run_checks(conn)}


@pytest.fixture
def faded(mem):
    """Ada talked for 30 weeks and stopped; Bob keeps the corpus going."""
    talk(mem, ADA, range(30))
    talk(mem, BOB, [100])
    shaped(mem, name="Ada Lovelace")
    return mem


# --- invariants ------------------------------------------------------------------

def test_a_clean_build_passes_every_invariant(faded):
    bad = [f.name for f in verify.run_checks(faded) if not f.ok and not f.advisory]
    assert bad == []


def test_nothing_built_yet_is_advisory(mem):
    only = verify.run_checks(mem)
    assert len(only) == 1 and only[0].advisory


def test_a_missing_shape_fails(faded):
    faded.execute("DELETE FROM changepoints")
    faded.execute("DELETE FROM shapes")
    assert not findings(faded)["every eligible relationship has a shape"].ok


def test_a_series_missing_its_empty_weeks_fails(faded):
    """Drop the silences and a fade becomes invisible."""
    faded.execute("DELETE FROM relationship_weeks WHERE messages = 0")
    assert not findings(faded)["every series spans the whole corpus"].ok


def test_weekly_counts_that_disagree_with_m2_fail(faded):
    faded.execute("UPDATE relationship_weeks SET messages = messages + 1 WHERE week = 0")
    assert not findings(faded)["series count M2's messages"].ok


def test_a_relationship_with_no_weeks_at_all_fails(faded):
    """Its shape is still there, and no other series is short: only the count can tell."""
    faded.execute("DELETE FROM relationship_weeks")
    assert not findings(faded)["series count M2's messages"].ok


def test_a_bracket_on_the_wrong_side_fails(faded):
    first = faded.execute("SELECT min(message_id) FROM person_messages").fetchone()[0]
    faded.execute("UPDATE changepoints SET last_before = ? WHERE kind = 'stop'", (first,))
    assert not findings(faded)["changepoints are bracketed truthfully"].ok, "before, but not the last"
    later = faded.execute("SELECT max(message_id) FROM person_messages").fetchone()[0]
    faded.execute("UPDATE changepoints SET last_before = ? WHERE kind = 'stop'", (later,))
    assert not findings(faded)["changepoints are bracketed truthfully"].ok


def test_a_bracket_must_cite_the_nearest_message_on_each_side(mem):
    """The right side is not enough: one message further off is the wrong evidence."""
    talk(mem, ADA, range(20))
    talk(mem, ADA, range(70, 100))
    talk(mem, BOB, [110])
    shaped(mem)
    name = "changepoints are bracketed truthfully"
    week, before, after = mem.execute("SELECT week, last_before, first_after FROM changepoints"
                                      " WHERE kind = 'start' AND last_before IS NOT NULL").fetchone()
    assert findings(mem)[name].ok
    for column, right, wrong in (("last_before", before, before - 1), ("first_after", after, after + 1)):
        mem.execute(f"UPDATE changepoints SET {column} = ? WHERE week = ?", (wrong, week))
        assert not findings(mem)[name].ok, column
        mem.execute(f"UPDATE changepoints SET {column} = ? WHERE week = ?", (right, week))
    assert findings(mem)[name].ok


def test_claiming_nothing_was_said_when_something_was_fails(mem):
    """NULL means silence. It may not be used to hide a message.

    Built on a return, where the change has a real message on each side, so
    nulling one is the only thing wrong with it. (An earlier version nulled a
    bracket and filled the other with someone else's message, and passed on
    that instead.)"""
    talk(mem, ADA, range(20))
    talk(mem, ADA, range(70, 100))
    talk(mem, BOB, [110])
    shaped(mem)
    assert findings(mem)["changepoints are bracketed truthfully"].ok
    mem.execute("UPDATE changepoints SET last_before = NULL WHERE kind = 'start'"
                " AND last_before IS NOT NULL")
    assert not findings(mem)["changepoints are bracketed truthfully"].ok


def test_a_shape_contradicting_its_pattern_fails(faded):
    faded.execute("UPDATE shapes SET shape = 'new'")
    assert not findings(faded)["shapes agree with their patterns"].ok


def test_a_new_relationship_that_went_briefly_quiet_is_consistent(mem):
    """off-on-off is a legitimate "new": the last silence is too short to be a
    fade. An earlier version of this check required "new" to end "on" and
    would have failed it."""
    talk(mem, ADA, range(60, 140))
    talk(mem, BOB, [150])
    shaped(mem)
    mem.execute("UPDATE shapes SET shape = 'new', pattern = 'off-on-off'")
    mem.execute("DELETE FROM changepoints")
    mem.execute("INSERT INTO changepoints (person_id, chat_kind, week, week_start, kind,"
                " rate_before, rate_after, active_before, active_after, last_before)"
                " SELECT person_id, chat_kind, 60, 0, 'start', 0, 1, 0, 1, 1 FROM shapes")
    mem.execute("INSERT INTO changepoints (person_id, chat_kind, week, week_start, kind,"
                " rate_before, rate_after, active_before, active_after, last_before)"
                " SELECT person_id, chat_kind, 145, 0, 'stop', 1, 0, 1, 0, 1 FROM shapes")
    assert findings(mem)["shapes agree with their patterns"].ok


def test_a_lost_direction_carried_wrongly_fails(mem):
    talk(mem, ADA, range(40))
    add_lost_sent(mem, ts=MONDAY + 3600)
    shaped(mem)
    assert findings(mem)["no shape assumes a lost direction"].ok
    mem.execute("UPDATE shapes SET direction_known = 1")
    assert not findings(mem)["no shape assumes a lost direction"].ok


def test_a_direction_dependent_shape_on_a_lost_direction_would_fail(mem, monkeypatch):
    """None of the five shapes needs direction today. The guard is there for
    the first one that does."""
    talk(mem, ADA, range(40))
    add_lost_sent(mem, ts=MONDAY + 3600)
    shaped(mem)
    shape = mem.execute("SELECT shape FROM shapes").fetchone()[0]
    monkeypatch.setattr(verify, "DIRECTION_DEPENDENT", (shape,))
    assert not findings(mem)["no shape assumes a lost direction"].ok


def test_a_fade_with_one_recent_exchange_is_a_review_not_a_failure(mem):
    talk(mem, ADA, range(30))
    talk(mem, ADA, [140], per_week=2)
    talk(mem, BOB, [150])
    shaped(mem)
    shape = mem.execute("SELECT shape FROM shapes s JOIN person_handles ph"
                        " ON ph.person_id = s.person_id WHERE ph.key = ?",
                        (f"tel:{ADA}",)).fetchone()[0]
    assert shape == "faded", "one exchange in a dormant relationship is not a revival"
    review = findings(mem)["faded, but not silent"]
    assert not review.ok and review.advisory


# --- the views -------------------------------------------------------------------

def test_a_sparkline_draws_silence_as_a_blank():
    line = sparkline([3] * 40 + [0] * 40 + [1] * 40, columns=12)
    assert line[:4] == "████" and line[4:8] == "    " and line[8:] == "████"


def test_any_activity_is_visible_however_little():
    """One active week in twenty rounds to nothing on an eight-step scale. It
    must still show: a blank means silence, and this was not silence."""
    assert sparkline([1] + [0] * 39, columns=2)[0] != " "


def test_markers_fall_under_their_week():
    assert markers([0, 60], 120, columns=12) == "^     ^"


def test_a_long_message_is_shortened_and_an_empty_one_explained():
    assert snippet("word " * 40).endswith('…"') and len(snippet("word " * 40)) <= 72
    assert "attachment" in snippet(None)


def test_the_list_numbers_each_relationship_for_judging(faded):
    out = io.StringIO()
    assert show_list(faded, 40, out=out) == 1
    text = out.getvalue()
    assert "Ada Lovelace" in text and "faded" in text
    assert "the shape word, not the sparkline" in text and "at least 15" in text


def test_the_list_says_how_many_people_and_why_some_appear_twice(mem):
    """25 relationships read as 25 people. Someone in both a direct chat and a
    group has one line for each, and the header has to say so."""
    from tests.fixtures.memdb import add_chat
    group = add_chat(mem, [ADA])
    talk(mem, ADA, range(30))
    for w in range(30):
        for i in range(4):
            add_message(mem, sender=ADA, chat_kind="group", chat_id=group,
                        ts=MONDAY + w * WEEK + i * 3600)
    shaped(mem, name="Ada Lovelace")
    out = io.StringIO()
    assert show_list(mem, 40, out=out) == 2
    text = out.getvalue()
    assert "2 relationships across 1 person" in text
    assert "1 person appears twice: once one-on-one, once in group chats" in text


def test_the_detail_dates_each_change_and_quotes_what_was_said(faded):
    out = io.StringIO()
    show_person(faded, "lovelace", out=out)
    text = out.getvalue()
    assert "week of 2024-07-" in text, "the fade, 30 weeks after 2024-01-01"
    assert '"see you soon"' in text and "(nothing since)" in text


def test_a_name_matching_two_people_asks_rather_than_guesses(faded):
    faded.execute("UPDATE persons SET name = 'Ada Byron' WHERE id = (SELECT person_id FROM"
                  " person_handles WHERE key = ?)", (f"tel:{BOB}",))
    out = io.StringIO()
    show_person(faded, "ada", out=out)
    assert "be more specific" in out.getvalue()


def test_a_lost_side_is_said_out_loud_in_the_detail(mem):
    talk(mem, ADA, range(40))
    add_lost_sent(mem, ts=MONDAY + 3600)
    shaped(mem, name="Ada Lovelace")
    out = io.StringIO()
    show_person(mem, "ada", out=out)
    assert "says nothing about who went quiet" in out.getvalue()


# --- the command line: what it prints by default --------------------------------

def run(env, *args):
    return subprocess.run([sys.executable, "-m", "conscience", *args], env=env,
                          capture_output=True, text=True,
                          cwd=Path(__file__).resolve().parent.parent)


def test_building_shapes_prints_no_names(faded, tmp_path):
    """The bare command is the one that is safe to run anywhere: counts only."""
    env = {**os.environ, "CONSCIENCE_DATA_DIR": str(tmp_path)}
    result = run(env, "shape")
    assert result.returncode == 0, result.stderr
    assert "Ada" not in result.stdout and "Lovelace" not in result.stdout
    assert ADA not in result.stdout and "see you soon" not in result.stdout


def test_showing_before_building_names_the_step_that_can_run_next(tmp_path):
    """M1's tables exist but nobody has been resolved: `shape` would fail on
    that, so the advice is `resolve`. (This test once expected `shape` — the
    old advice, which named the missing table's layer rather than the first
    step not yet run.)"""
    env = {**os.environ, "CONSCIENCE_DATA_DIR": str(tmp_path)}
    conn = memory_db(tmp_path / "memory.db")
    conn.close()
    result = run(env, "shape", "--list")
    assert result.returncode == 1 and "conscience resolve" in result.stderr
    assert "Traceback" not in result.stderr



# --- the edge cases the M4.3 audit found ---------------------------------------

def test_a_name_with_an_accented_capital_can_be_found(faded):
    """SQLite's lower() leaves "É" alone, so matching in SQL could never find
    "Élise" by typing "élise" — or by typing "Élise"."""
    faded.execute("UPDATE persons SET name = 'Élise Durand' WHERE name = 'Ada Lovelace'")
    for query in ("élise", "ÉLISE", "Élise"):
        out = io.StringIO()
        assert show_person(faded, query, out=out) == 1, query
        assert "Élise Durand" in out.getvalue()


def test_an_underscore_is_an_underscore_not_a_wildcard(faded):
    out = io.StringIO()
    assert show_person(faded, "_", out=out) == 0
    assert "No one matches" in out.getvalue()


def test_a_list_with_nothing_to_show_says_why(mem):
    talk(mem, ADA, range(3))
    shaped(mem)
    out = io.StringIO()
    assert show_list(mem, 40, out=out) == 0
    assert "50+ messages" in out.getvalue() and "12+ active weeks" in out.getvalue()


def test_a_contact_who_never_wrote_is_explained_not_left_blank(faded):
    faded.execute("UPDATE persons SET name = 'Bob Silent' WHERE id = (SELECT person_id FROM"
                  " person_handles WHERE key = ?)", (f"tel:{BOB}",))
    faded.execute("DELETE FROM relationships WHERE person_id = (SELECT person_id FROM"
                  " person_handles WHERE key = ?)", (f"tel:{BOB}",))
    out = io.StringIO()
    show_person(faded, "silent", out=out)
    assert "No messages with them" in out.getvalue()


def test_an_empty_list_is_not_an_error_at_the_command_line(mem, tmp_path):
    talk(mem, ADA, range(3))
    shaped(mem)
    env = {**os.environ, "CONSCIENCE_DATA_DIR": str(tmp_path)}
    result = run(env, "shape", "--list")
    assert result.returncode == 0 and "No relationship has a shape yet" in result.stdout


# --- the detail view, from the owner's example ----------------------------------

@pytest.fixture
def returned(mem):
    """Ada, active in one group, quiet for 40 weeks, then active in another."""
    from tests.fixtures.memdb import add_chat
    study = add_chat(mem, [ADA], source_id="study")
    party = add_chat(mem, [ADA, BOB], source_id="party")
    mem.execute("UPDATE chats SET name = 'Study group' WHERE source_id = 'study'")
    for weeks, chat in ((range(0, 25), study), (range(65, 90), party)):
        for w in weeks:
            for i in range(3):
                add_message(mem, sender=ADA, chat_kind="group", chat_id=chat,
                            ts=MONDAY + w * WEEK + i * 3600, text=f"week {w}")
    talk(mem, BOB, [140])
    shaped(mem, name="Ada Lovelace")
    return mem


def test_a_stop_and_the_start_after_it_are_one_silence_not_two(returned):
    """They bracket the same gap, so they quote the same two messages. Printed
    as two entries, the owner saw every quote twice."""
    out = io.StringIO()
    show_person(returned, "lovelace", out=out)
    text = out.getvalue()
    assert "quiet 2024-06-" in text and "weeks" in text
    assert text.count('"week 24"') == 1, "the last message before the gap, quoted once"
    assert text.count('"week 65"') == 1, "the first message after it, quoted once"


def test_the_pattern_is_said_as_the_months_they_were_talking(returned):
    out = io.StringIO()
    show_person(returned, "lovelace", out=out)
    text = out.getvalue()
    assert "active Jan 2024 – Jun 2024" in text and ", then Mar 2025 – Sep 2025" in text
    assert "off-on" not in text, "the code is for the machine; the months are for the person"


def test_each_group_stretch_says_which_chat_it_was(returned):
    """The group series joins every chat you share. Two stretches a year apart
    can be two different groups, and the owner needs to know which."""
    out = io.StringIO()
    show_person(returned, "lovelace", out=out)
    text = out.getvalue()
    assert "in “Study group”" in text
    assert "in an unnamed group of 3" in text


def test_a_relationship_never_clearly_on_is_not_called_active_throughout():
    """Twelve active weeks in 152 clears the eligibility gate but not the 8%
    "on" threshold: no stretch, no changes — and it must not read as active
    the whole time."""
    from conscience.signal.display import _active_stretches
    assert _active_stretches(None, 1, "direct", [0] * 152, [], "off") == []
