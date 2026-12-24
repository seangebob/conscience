"""One person's messages, filtered: the rules scripts/messages.py and the page's
message explorer both follow, so the terminal and the page agree on what a
filter returns.

Which messages are someone's is person_messages' answer: a direct chat with
them, both ways, and what they wrote in groups — never yours to a room, which
was addressed to no one in particular. A day filter takes whole local days,
the last one included. Text is matched by casefold, not SQL LIKE: SQLite folds
only ASCII case, and LIKE reads `_` as any character. Messages without text
are never returned by a filter: there is nothing in them to have matched.
"""

import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta

CHATS = ("direct", "group", "all")
WHO = ("them", "me", "both")


@dataclass(frozen=True)
class Filters:
    start: datetime | None = None   # first local day shown
    end: datetime | None = None     # last local day shown, included
    grep: str = ""                  # any case; empty = all
    chat: str = "all"               # one of CHATS
    who: str = "both"               # one of WHO


def bounds(start: datetime | None, end: datetime | None) -> tuple[int | None, int | None]:
    """The unix span of local days `start` to `end`: from the first's midnight
    to the midnight after the last, which is excluded."""
    return (int(start.timestamp()) if start else None,
            int((end + timedelta(days=1)).timestamp()) if end else None)


def matches(text: str, grep: str) -> bool:
    return not grep or grep.casefold() in text.casefold()


def person_messages(conn: sqlite3.Connection, person_id: int, f: Filters) -> list[tuple]:
    """(id, ts_unix, chat_kind, is_from_me, chat name, text), oldest first."""
    sql = ("SELECT m.id, m.ts_unix, m.chat_kind, m.is_from_me, c.name, m.text"
           " FROM person_messages pm JOIN messages m ON m.id = pm.message_id"
           " LEFT JOIN chats c ON c.id = m.chat_id"
           " WHERE pm.person_id = ? AND m.text IS NOT NULL")
    params: list = [person_id]
    lo, hi = bounds(f.start, f.end)
    if lo is not None:
        sql += " AND m.ts_unix >= ?"
        params.append(lo)
    if hi is not None:
        sql += " AND m.ts_unix < ?"
        params.append(hi)
    if f.chat != "all":
        sql += " AND m.chat_kind = ?"
        params.append(f.chat)
    if f.who != "both":
        sql += " AND m.is_from_me = ?"
        params.append(1 if f.who == "me" else 0)
    rows = conn.execute(sql + " ORDER BY m.ts_unix, m.id", params).fetchall()
    return [r for r in rows if matches(r[5], f.grep)]


def fold_table() -> dict[str, str]:
    """What a browser must add to toLowerCase() to fold as Python's casefold() does.

    JavaScript has no casefold. Lowercasing first and then replacing each
    character this table names gives casefold's answer for every character
    whose two differ (ß is ss, ς is σ, ﬁ is fi); the page's explorer folds
    with it, so its search matches what this module's would.
    """
    out = {}
    for code in range(sys.maxunicode + 1):
        c = chr(code)
        if 0xD800 <= code <= 0xDFFF or c.lower() != c:
            continue
        if c.casefold() != c:
            out[c] = c.casefold()
    return out
