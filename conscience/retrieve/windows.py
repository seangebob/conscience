"""M5.2: conversations cut into windows of a few messages — the unit of retrieval.

A lone "lol" or "ok" embeds to noise; what it meant lives in the messages
around it. So nothing is embedded alone. The unit is a window: up to five
consecutive messages of one conversation.

What counts as one conversation:

  Direct: everything between you and one person, in whichever chat it
  happened. Keyed by M2's person, not by chat — the same person on iMessage
  and SMS is one conversation, and 434 direct messages here have no chat at
  all, so keying by chat would lose them.

  Group: one room, everyone in it, you included. A group relationship later
  takes the windows its person wrote in.

  A silence of more than an hour ends a conversation. Measured, not assumed:
  88% of consecutive messages here arrive within the hour, and stretching the
  cut to 12 hours only reaches 93% — beyond an hour, a gap is the end of one
  exchange and the start of another.

Windows split a conversation into fives, with the last two balanced so none is
left holding one or two messages when it could hold three. Adding messages
later changes at most the last two windows of the conversation they join:
everything before is the same text, so its cached embedding still applies.

Only messages with text are windowed. A photo has nothing to embed or quote.
"""

import hashlib
import sqlite3
from collections import Counter

from conscience.db import sql_values
from conscience.retrieve import drop_retrieve
from conscience.sources.base import CHAT_KINDS

SESSION_GAP = 3600   # seconds of silence that end a conversation
WINDOW = 5           # messages per window, at most
MIN_WINDOW = 3       # the fewest a window is left with when a conversation has more

SCHEMA = [
    f"""CREATE TABLE windows (
        id           INTEGER PRIMARY KEY,
        chat_kind    TEXT NOT NULL CHECK (chat_kind IN {sql_values(CHAT_KINDS)}),
        person_id    INTEGER REFERENCES persons(id),   -- direct: whose conversation
        chat_id      INTEGER REFERENCES chats(id),     -- group: which room
        conversation INTEGER NOT NULL,     -- nth conversation in its stream, from 0
        first_ts     INTEGER NOT NULL,
        last_ts      INTEGER NOT NULL,
        messages     INTEGER NOT NULL CHECK (messages BETWEEN 1 AND {WINDOW}),
        from_me      INTEGER NOT NULL,     -- how many of them you sent
        words        INTEGER NOT NULL,     -- how much there is to read
        text_hash    TEXT NOT NULL,        -- sha256 of the text: the embedding's cache key
        CHECK ((chat_kind = 'direct') = (person_id IS NOT NULL)),
        CHECK ((chat_kind = 'group') = (chat_id IS NOT NULL)),
        CHECK (first_ts <= last_ts)
    )""",
    "CREATE INDEX windows_person ON windows (person_id, first_ts)",
    "CREATE INDEX windows_chat ON windows (chat_id, first_ts)",
    """CREATE TABLE window_messages (
        window_id  INTEGER NOT NULL REFERENCES windows(id),
        position   INTEGER NOT NULL,
        message_id INTEGER NOT NULL UNIQUE REFERENCES messages(id),   -- in one window only
        PRIMARY KEY (window_id, position)
    )""",
]


def split(n: int) -> list[int]:
    """Window sizes for a conversation of `n` messages, in order."""
    if n <= WINDOW:
        return [n]
    sizes = [WINDOW] * (n // WINDOW)
    rest = n % WINDOW
    if rest == 0:
        return sizes
    if rest >= MIN_WINDOW:
        return sizes + [rest]
    tail = WINDOW + rest                   # 6 or 7, shared by the last two
    return sizes[:-1] + [(tail + 1) // 2, tail // 2]


def window_text(texts: list[str]) -> str:
    return "\n".join(texts)


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _streams(conn: sqlite3.Connection, counts: Counter) -> dict[tuple, list[tuple]]:
    """Messages with text, grouped into streams, each in time order."""
    streams: dict[tuple, list[tuple]] = {}
    for mid, kind, chat_id, person_id, person_ok, ts, is_from_me, text in conn.execute(
        "SELECT m.id, m.chat_kind, m.chat_id, pm.person_id,"
        "       p.kind = 'person' AND p.is_self = 0, m.ts_unix, m.is_from_me, m.text"
        " FROM messages m"
        " LEFT JOIN person_messages pm ON pm.message_id = m.id AND m.chat_kind = 'direct'"
        " LEFT JOIN persons p ON p.id = pm.person_id"
        " WHERE m.text IS NOT NULL AND m.text != ''"
        " ORDER BY m.ts_unix, m.id"
    ):
        if kind == "direct":
            if person_id is None:
                counts["skipped_no_person"] += 1       # the source lost who it was with
                continue
            if not person_ok:
                counts["skipped_not_a_person"] += 1    # a service, or a note to yourself
                continue
            key = ("direct", person_id)
        else:
            if chat_id is None:
                counts["skipped_no_chat"] += 1   # distinct lost rooms cannot be combined
                continue
            key = ("group", chat_id)
        streams.setdefault(key, []).append((mid, ts, is_from_me, text))
    return streams


def build_windows(conn: sqlite3.Connection, *, manage_transaction: bool = True) -> dict:
    """Rebuild windows from M1's messages and M2's people. Embeds nothing."""
    counts: Counter = Counter()
    sizes: Counter = Counter()
    if manage_transaction:
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
    try:
        drop_retrieve(conn)
        for stmt in SCHEMA:
            conn.execute(stmt)
        streams = _streams(conn, counts)
        for (kind, key), rows in streams.items():
            conversations: list[list[tuple]] = [[rows[0]]]
            for prev, row in zip(rows, rows[1:]):
                if row[1] - prev[1] > SESSION_GAP:
                    conversations.append([])
                conversations[-1].append(row)
            counts["conversations"] += len(conversations)
            counts["single_message_conversations"] += sum(len(c) == 1 for c in conversations)
            for number, conversation in enumerate(conversations):
                start = 0
                for size in split(len(conversation)):
                    _insert(conn, kind, key, number, conversation[start:start + size])
                    sizes[size] += 1
                    start += size
            counts["windowed"] += len(rows)
        report = {
            "streams": len(streams),
            "streams_direct": sum(k == "direct" for k, _ in streams),
            "streams_group": sum(k == "group" for k, _ in streams),
            "messages_with_text": counts["windowed"] + counts["skipped_no_person"]
                                  + counts["skipped_not_a_person"] + counts["skipped_no_chat"],
            **{k: counts[k] for k in ("windowed", "skipped_no_person", "skipped_not_a_person",
                                      "skipped_no_chat",
                                      "conversations", "single_message_conversations")},
            "windows": sum(sizes.values()),
            "sizes": {size: sizes[size] for size in range(1, WINDOW + 1)},
        }
        if manage_transaction:
            conn.execute("COMMIT")
    except BaseException:
        if manage_transaction:
            conn.execute("ROLLBACK")
        raise
    return report


def _insert(conn, kind: str, key: int, number: int, rows: list[tuple]) -> None:
    text = window_text([r[3] for r in rows])
    cur = conn.execute(
        "INSERT INTO windows (chat_kind, person_id, chat_id, conversation, first_ts, last_ts,"
        " messages, from_me, words, text_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (kind, key if kind == "direct" else None, key if kind == "group" else None, number,
         rows[0][1], rows[-1][1], len(rows), sum(r[2] for r in rows), len(text.split()),
         text_hash(text)))
    conn.executemany(
        "INSERT INTO window_messages (window_id, position, message_id) VALUES (?, ?, ?)",
        [(cur.lastrowid, i, r[0]) for i, r in enumerate(rows)])


def texts(conn: sqlite3.Connection) -> dict[str, str]:
    """Each window's text by its hash — what the embedding cache is keyed on."""
    parts: dict[int, tuple[str, list[str]]] = {}
    for window_id, digest, text in conn.execute(
        "SELECT w.id, w.text_hash, m.text FROM windows w"
        " JOIN window_messages wm ON wm.window_id = w.id"
        " JOIN messages m ON m.id = wm.message_id ORDER BY w.id, wm.position"
    ):
        parts.setdefault(window_id, (digest, []))[1].append(text)
    return {digest: window_text(lines) for digest, lines in parts.values()}


def format_report(r: dict) -> str:
    sizes = ", ".join(f"{n}: {count:,}" for n, count in r["sizes"].items())
    lines = [
        f"messages with text         {r['messages_with_text']:>6,}",
        f"  in a window              {r['windowed']:>6,}",
        f"  direct, no person        {r['skipped_no_person']:>6,}   (the source lost who it was with)",
        f"  direct, not a person     {r['skipped_not_a_person']:>6,}   (services, notes to yourself)",
        f"  group, no room           {r['skipped_no_chat']:>6,}   (the source lost which chat)",
        f"conversations              {r['conversations']:>6,}"
        f"   across {r['streams_direct']:,} people and {r['streams_group']:,} group chats",
        f"  a single message         {r['single_message_conversations']:>6,}",
        f"windows                    {r['windows']:>6,}   (by messages held — {sizes})",
    ]
    return "\n".join(lines)
