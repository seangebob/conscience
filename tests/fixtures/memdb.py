"""A memory.db carrying M1's real schema, for M2 tests.

M2 is built on the tables M1 writes, so testing it against a hand-written
approximation of those tables proves less than it appears to: the approximation
drifts, and the tests keep passing while the real query breaks. The schema here
comes from the pipeline itself.
"""

import sqlite3

from conscience.db import open_memory
from conscience.ingest.pipeline import SCHEMA, unix_to_iso

SOURCE = "imessage_mac"
T0 = 1_700_000_000   # 2023-11-14T22:13:20Z


def memory_db(path) -> sqlite3.Connection:
    conn = open_memory(path)
    for stmt in SCHEMA:
        conn.execute(stmt)
    return conn


def add_handle(conn, raw, *, region="CA", is_self=0, source=SOURCE) -> None:
    conn.execute("INSERT INTO handles (source, raw, region, is_self) VALUES (?, ?, ?, ?)",
                 (source, raw, region, is_self))


def add_chat(conn, members, *, kind="group", source=SOURCE, source_id=None) -> int:
    """A chat and its membership. Group chats need this; direct ones rarely do."""
    source_id = source_id or f"chat{conn.execute('SELECT count(*) FROM chats').fetchone()[0] + 1}"
    cur = conn.execute("INSERT INTO chats (source, source_id, kind) VALUES (?, ?, ?)",
                       (source, source_id, kind))
    conn.executemany("INSERT INTO chat_members (chat_id, handle, is_current) VALUES (?, ?, 1)",
                     [(cur.lastrowid, m) for m in members])
    return cur.lastrowid


def add_message(conn, *, sender=None, counterpart=None, chat_kind="direct", from_me=0,
                ts=T0, source=SOURCE, chat_id=None, chat_link="linked",
                text="hello", unknown_recipient=False) -> int:
    source_id = str(conn.execute("SELECT count(*) FROM messages").fetchone()[0] + 1)
    cur = conn.execute(
        "INSERT INTO messages (source, source_id, chat_id, chat_kind, chat_link, is_from_me,"
        " sender, counterpart, ts_unix, ts_utc, text, text_source, has_attachment)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)",
        (source, source_id, chat_id, chat_kind, chat_link, from_me, sender, counterpart,
         ts, unix_to_iso(ts), text, "text" if text else "none"))
    if unknown_recipient:
        conn.execute("INSERT INTO ingest_misses (source, source_id, message_id, reason)"
                     " VALUES (?, ?, ?, 'unknown_recipient')",
                     (source, source_id, cur.lastrowid))
    return cur.lastrowid


def add_lost_sent(conn, *, ts=T0, source=SOURCE) -> int:
    """A message you sent whose recipient the source never recorded."""
    return add_message(conn, from_me=1, chat_kind="direct", chat_link="unlinked",
                       ts=ts, source=source, unknown_recipient=True)
