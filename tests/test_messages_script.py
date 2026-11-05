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
    assert code == 1 and "memgraph resolve" in out


def test_messages_without_text_are_skipped_even_when_searching(db):
    _, out = run(db, "--person", "0123", "--from", "2025-04-01", "--grep", "april")
    assert shown(out) == ["april now"]


def test_never_writes(db):
    before = db.read_bytes()
    run(db, "--person", "0123")
    assert db.read_bytes() == before
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        messages.open_readonly(db).execute("DELETE FROM messages")
