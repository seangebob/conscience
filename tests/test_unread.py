"""scripts/unread.sh: unread messages from the snapshot, without marking anything read."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from conscience.sources.imessage import STYLE_DIRECT, STYLE_GROUP
from conscience.demo.chatdb import APPLE_EPOCH, ChatDB, ns
from tests.fixtures.memdb import add_handle, memory_db
from tests.fixtures.story import resolve

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "unread.sh"
ADA, BOB = "+16135550123", "+16135550124"
T = 1_730_000_000


@pytest.fixture
def data(tmp_path):
    data = tmp_path / "data"
    snaps = data / "snapshots"
    snaps.mkdir(parents=True)
    db = ChatDB(snaps / "chat.db")
    db.handle(1, ADA)
    db.handle(2, BOB)
    db.chat(10, STYLE_DIRECT, [1])
    db.chat(20, STYLE_GROUP, [1, 2], name="Lake trip")
    unread = [
        db.message(chat=10, date=ns(T + 60), text="second unread, direct", handle=1),
        db.message(chat=20, date=ns(T), text="first unread, in the group", handle=2,
                   roomname="chat20"),
        db.message(chat=10, date=ns(T + 120), text=None, handle=1, attachment=True),
        db.message(chat=10, date=T + 30 - APPLE_EPOCH, text="old seconds-epoch row", handle=1),
    ]
    db.message(chat=10, date=ns(T + 5), text="already read", handle=1)
    db.message(chat=10, date=ns(T + 6), text="mine, never 'unread'", from_me=True)
    db.message(chat=10, date=ns(T + 7), text="a tapback", handle=1, assoc=2000)
    db.message(chat=20, date=ns(T + 8), text="someone joined", handle=2, item_type=1)
    db.conn.execute("ALTER TABLE message ADD COLUMN is_read INTEGER DEFAULT 1")
    db.conn.executemany("UPDATE message SET is_read = 0 WHERE ROWID = ?", [(m,) for m in unread])
    db.conn.execute("UPDATE message SET is_read = 0 WHERE is_from_me = 1 OR associated_message_type"
                    " != 0 OR item_type != 0")
    db.done()
    (snaps / "manifest.json").write_text(json.dumps({"created_at": "2026-11-06T09:00:00Z"}))
    return data


def named(data):
    conn = memory_db(data / "memory.db")
    for raw in (ADA, BOB):
        add_handle(conn, raw)
    resolve(conn)
    conn.execute("UPDATE persons SET name = 'Ada Lovelace' WHERE id = (SELECT person_id FROM"
                 " person_handles WHERE key = ?)", (f"tel:{ADA}",))
    conn.commit()
    conn.close()


def run(data, *args):
    env = {**os.environ, "CONSCIENCE_DATA_DIR": str(data)}
    return subprocess.run(["bash", str(SCRIPT), *args], env=env, capture_output=True, text=True)


def rows(out):
    return [line for line in out.splitlines()[2:] if line and not line.endswith("taken"
            " 2026-11-06T09:00:00Z.")]


def test_every_unread_message_received_oldest_first_and_nothing_else(data):
    r = run(data, "--no-snapshot")
    assert r.returncode == 0, r.stderr
    texts = [line.rstrip().split("  ")[-1].strip() for line in rows(r.stdout)]
    assert texts == ["first unread, in the group", "old seconds-epoch row",
                     "second unread, direct", "[attachment or rich text]"]
    assert r.stdout.rstrip().endswith("4 unread, as of the snapshot taken 2026-11-06T09:00:00Z.")


def test_senders_are_named_where_memory_knows_them_and_chats_by_name(data):
    named(data)
    out = run(data, "--no-snapshot").stdout
    group, *direct = rows(out)
    assert BOB in group and "Lake trip" in group             # no name for Bob: his number
    assert all("Ada Lovelace" in line and "direct" in line for line in direct)
    assert ADA not in out


def test_without_memory_every_sender_is_a_handle(data):
    out = run(data, "--no-snapshot").stdout
    assert ADA in out and BOB in out and "Ada Lovelace" not in out


def test_nothing_is_written_to_either_database(data):
    named(data)
    before = {p: p.read_bytes() for p in (data / "snapshots" / "chat.db", data / "memory.db")}
    run(data, "--no-snapshot")
    assert {p: p.read_bytes() for p in before} == before


def test_with_no_snapshot_it_says_how_to_take_one(tmp_path):
    r = run(tmp_path / "empty", "--no-snapshot")
    assert r.returncode == 1 and "run ./scripts/snapshot.sh" in r.stderr


def test_without_the_flag_it_takes_a_snapshot_first(data, tmp_path):
    env = {**os.environ, "CONSCIENCE_DATA_DIR": str(data),
           "CONSCIENCE_MESSAGES_DIR": str(tmp_path / "no-messages-here")}
    r = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True)
    assert r.returncode != 0 and "cannot read" in r.stderr     # snapshot.sh's own refusal


def test_every_database_it_opens_is_opened_read_only():
    """It only reads; -readonly makes that the database's rule, not just this script's.
    Three opens: memory.db, to see whether it is resolved yet; the snapshot (with
    memory.db attached) for the list; the snapshot for the count."""
    import re

    calls = re.findall(r"^\s*(?:[\w\"$]+=\"\$\()?(sqlite3\b[^\n]*)", SCRIPT.read_text(), re.M)
    assert len(calls) == 3 and all(" -readonly " in f" {c} " for c in calls)


def test_a_folder_name_cannot_reach_the_sql(data):
    """Whatever the folder is called, it stays a path: a name that would close
    the SQL string and attach something else does neither."""
    import hashlib

    named(data)
    plain = rows(run(data, "--no-snapshot").stdout)
    folder = data.rename(data.with_name("x' AS mem; ATTACH 'evil.db"))
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
              for p in (folder / "memory.db", folder / "snapshots" / "chat.db")}
    r = run(folder, "--no-snapshot")
    assert r.returncode == 0, r.stderr
    assert "Ada Lovelace" in r.stdout and rows(r.stdout) == plain
    # An attach that broke out would make evil.db where sqlite3 ran, or beside the data.
    assert not (Path.cwd() / "evil.db").exists() and not list(folder.parent.rglob("evil.db"))
    after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
             for p in (folder / "memory.db", folder / "snapshots" / "chat.db")}
    assert after == before                                  # nothing written to either


@pytest.mark.parametrize("persons", [False, True])
def test_a_partly_built_memory_db_falls_back_to_handles(data, persons):
    """Tables from `ingest` and none or not all of `resolve`'s: handles stand in."""
    plain = rows(run(data, "--no-snapshot").stdout)          # no memory.db at all
    conn = memory_db(data / "memory.db")
    if persons:
        conn.execute("CREATE TABLE IF NOT EXISTS persons (id INTEGER PRIMARY KEY, name TEXT)")
    conn.commit()
    conn.close()
    r = run(data, "--no-snapshot")
    assert r.returncode == 0, r.stderr
    assert ADA in r.stdout and rows(r.stdout) == plain


def test_tables_gone_between_the_check_and_the_list_fall_back_to_handles(data, tmp_path):
    """`ingest` can finish between the check that memory.db is resolved and the
    query that uses it, removing the tables the names come from: the list is
    still shown, by handle."""
    import shutil

    named(data)
    plain = rows(run(data, "--no-snapshot").stdout)
    real = shutil.which("sqlite3")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    calls = tmp_path / "calls"
    (bin_ / "sqlite3").write_text(f"""#!/bin/sh
n=$(($(cat "{calls}" 2>/dev/null || echo 0) + 1)); echo $n > "{calls}"
if [ "$n" = 2 ]; then    # just after the check: ingest rebuilds memory.db
  "{real}" "{data / 'memory.db'}" "DROP TABLE person_handles; DROP TABLE persons;"
fi
exec "{real}" "$@"
""")
    (bin_ / "sqlite3").chmod(0o700)
    env = {**os.environ, "CONSCIENCE_DATA_DIR": str(data), "PATH": f"{bin_}:{os.environ['PATH']}"}
    r = subprocess.run(["bash", str(SCRIPT), "--no-snapshot"], env=env, capture_output=True,
                       text=True)
    assert r.returncode == 0, r.stderr
    assert ADA in r.stdout and "Ada Lovelace" not in r.stdout
    assert len(rows(r.stdout)) == len(plain)
