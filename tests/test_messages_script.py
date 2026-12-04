"""scripts/messages.py: one person's messages, filtered."""

import importlib.util
import io
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from tests.fixtures.memdb import add_chat, add_handle, add_message, memory_db
from tests.fixtures.story import resolve

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "messages.py"
spec = importlib.util.spec_from_file_location("messages_script", SCRIPT)
messages = importlib.util.module_from_spec(spec)
spec.loader.exec_module(messages)

ADA, BOB, ME = "+16135550123", "+16135550124", "+16135550199"


def ts(day: str, hour: int = 12) -> int:
    return int(datetime.strptime(f"{day} {hour}", "%Y-%m-%d %H").timestamp())


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "memory.db"
    conn = memory_db(path)
    for raw in (ADA, BOB):
        add_handle(conn, raw)
    add_handle(conn, ME, is_self=1)
    add_message(conn, sender=ADA, counterpart=ADA, ts=ts("2025-03-01"), text="Dinner friday?")
    add_message(conn, from_me=1, counterpart=ADA, ts=ts("2025-03-01", 13), text="yes!")
    add_message(conn, sender=ADA, counterpart=ADA, ts=ts("2025-03-31", 23), text="late in march")
    add_message(conn, sender=ADA, counterpart=ADA, ts=ts("2025-04-01", 1), text="april now")
    add_message(conn, sender=ADA, counterpart=ADA, ts=ts("2025-04-02"), text=None)  # a photo
    room = add_chat(conn, [ADA, BOB])
    add_message(conn, sender=ADA, chat_kind="group", chat_id=room, ts=ts("2025-03-02"),
                text="group hello")
    add_message(conn, from_me=1, chat_kind="group", chat_id=room, ts=ts("2025-03-02", 13),
                text="mine to the room")
    add_message(conn, sender=BOB, counterpart=BOB, ts=ts("2025-03-03"), text="bob's dinner")
    resolve(conn)
    conn.commit()
    conn.close()
    return path


def run(db, *argv):
    out = io.StringIO()
    code = messages.main(list(argv), db=db, out=out)
    return code, out.getvalue()


def shown(output):
    return [line.split(": ", 1)[1] for line in output.splitlines() if line.startswith("#")]


def test_everything_for_one_person_oldest_first(db):
    code, out = run(db, "--person", "0123")
    assert code == 0
    # Their direct chat both ways, their group message, never yours to the room or Bob's.
    assert shown(out) == ["Dinner friday?", "yes!", "group hello", "late in march", "april now"]
    assert out.rstrip().endswith("5 messages.")


def test_date_range_includes_the_whole_last_day(db):
    _, out = run(db, "--person", "0123", "--from", "2025-03-02", "--to", "2025-03-31")
    assert shown(out) == ["group hello", "late in march"]


@pytest.mark.parametrize("argv, expected", [
    (["--grep", "DINNER"], ["Dinner friday?"]),
    (["--chat", "group"], ["group hello"]),
    (["--chat", "direct", "--who", "me"], ["yes!"]),
    (["--who", "them", "--limit", "2"], ["Dinner friday?", "group hello"]),
    (["--limit", "2", "--newest"], ["late in march", "april now"]),
])
def test_filters(db, argv, expected):
    _, out = run(db, "--person", "0123", *argv)
    assert shown(out) == expected


def test_limit_says_how_many_matched(db):
    _, out = run(db, "--person", "0123", "--limit", "2")
    assert out.rstrip().endswith("2 of 5 messages.")


def test_ambiguous_or_unknown_person_shows_nothing(db):
    code, out = run(db, "--person", "+1613")
    assert code == 1 and "2 people match" in out and not shown(out)
    code, out = run(db, "--person", "nobody")
    assert code == 1 and "No one matches" in out


def test_needs_a_person(db):
    with pytest.raises(SystemExit):
        run(db)


def test_before_resolve_says_what_to_run(tmp_path):
    code, out = run(tmp_path / "missing.db", "--person", "ada")
    assert code == 1 and "conscience resolve" in out


def test_messages_without_text_are_skipped_even_when_searching(db):
    _, out = run(db, "--person", "0123", "--from", "2025-04-01", "--grep", "april")
    assert shown(out) == ["april now"]


def test_never_writes(db):
    before = db.read_bytes()
    run(db, "--person", "0123")
    assert db.read_bytes() == before
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        messages.open_readonly(db).execute("DELETE FROM messages")


# --- names that are part of other names (shared find_person, every --person view) ---

AR, ARTHUR, MARK, SAM1, SAM2, SAMANTHA = ("+16135550131", "+16135550132", "+16135550133",
                                          "+16135550134", "+16135550135", "+16135550136")


@pytest.fixture
def crowd(tmp_path):
    path = tmp_path / "memory.db"
    conn = memory_db(path)
    add_handle(conn, ME, is_self=1)
    # "Ar " as Contacts can store it: a stray space must not cost the exact match.
    names = {AR: "Ar ", ARTHUR: "Arthur Dent", MARK: "Mark", SAM1: "Sam", SAM2: "Sam",
             SAMANTHA: "Samantha"}
    for i, raw in enumerate(names):
        add_handle(conn, raw)
        add_message(conn, sender=raw, counterpart=raw, ts=ts("2025-03-01") + i,
                    text=f"from {names[raw]} at {raw}")
    resolve(conn)
    for raw, name in names.items():
        conn.execute("UPDATE persons SET name = ? WHERE id = (SELECT person_id FROM person_handles"
                     " WHERE key = ?)", (name, f"tel:{raw}"))
    conn.commit()
    conn.close()
    return path


@pytest.mark.parametrize("query", ["ar", "AR", " Ar "])
def test_a_whole_name_wins_over_names_containing_it(crowd, query):
    code, out = run(crowd, "--person", query)
    assert code == 0
    assert shown(out) == [f"from Ar at {AR}"]
    assert "only exact match" in out and "2 other names contain it" in out


def test_one_other_name_is_counted_in_the_singular(crowd):
    conn = sqlite3.connect(crowd)
    conn.execute("UPDATE persons SET name = 'Bob' WHERE name = 'Mark'")
    conn.commit()
    conn.close()
    _, out = run(crowd, "--person", "ar")
    assert "(1 other name contains it)" in out


def test_a_piece_of_a_name_still_lists_everyone_it_matches(crowd):
    code, out = run(crowd, "--person", "a")
    assert code == 1 and not shown(out)
    assert "6 people match" in out
    assert all(raw in out for raw in (AR, ARTHUR, MARK, SAM1, SAM2, SAMANTHA))


def test_two_people_with_one_name_are_told_apart_by_handle(crowd):
    code, out = run(crowd, "--person", "sam")
    assert code == 1 and not shown(out)
    assert "2 people match 'sam' exactly" in out
    assert SAM1 in out and SAM2 in out          # the list says what to type instead
    assert SAMANTHA not in out                  # only the exact matches are the question
    code, out = run(crowd, "--person", SAM2)
    assert code == 0 and shown(out) == [f"from Sam at {SAM2}"]


def test_a_whole_handle_wins_over_longer_ones(crowd, tmp_path):
    conn = sqlite3.connect(crowd)
    conn.execute("UPDATE person_handles SET key = 'shortcode:12' WHERE key = ?", (f"tel:{MARK}",))
    conn.execute("UPDATE person_handles SET key = 'shortcode:123' WHERE key = ?", (f"tel:{AR}",))
    conn.commit()
    conn.close()
    _, out = run(crowd, "--person", "12")
    assert "Showing Mark" in out
