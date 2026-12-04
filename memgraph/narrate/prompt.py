"""M6.1: the prompt — numbered messages in, one cited sentence per line out.

The model sees only the windows M5 picked for one relationship, oldest first,
each message numbered from 1. Nothing else is in the prompt: not the shape M4
found, not the moment M5 picked a window for. Every fact the model is given
is a message, so every fact it states can be checked against one — a label
like "last before it went quiet" would invite a sentence no message supports.

Numbers are local to the prompt, not message ids: short numbers are harder to
garble, and "cited something it was never shown" becomes a range check. The
input and the citations use the same brackets, so the likeliest drift — the
model copying the brackets it was shown — is the format itself.

Every wording of the prompt has a version, and every claim records the
version it came from. A test holds the text to its version's hash, so the
wording cannot change without a new version, and M7's numbers always name the
prompt they measure.
"""

import hashlib
import sqlite3
from dataclasses import dataclass
from datetime import datetime

PROMPT_VERSION = "narrate-1"

SYSTEM = """\
You summarize text-message conversations accurately, and you cite every statement.

Rules:
- Write 3 to 6 sentences, one per line, in the order things happened.
- End every sentence with the numbers of the messages that show it, in square brackets, like [4] or [4, 7].
- Cite only numbers from the list you are given.
- Write only what the messages show. No guesses about feelings, reasons or anything they do not say.
- Call the user "you".
- Output only the sentences: no heading, no bullets, no notes.

Example of the format, about other people:
You and Sam planned a hiking trip for the long weekend. [3, 5]
Sam asked you to bring the tent. [6]"""

USER = """\
Messages between you and {who}, {where}, oldest first:

{messages}

Write 3 to 6 sentences about you and {who}, using only these messages."""

# Every version ever used, with the hash of its wording. Change the wording,
# add a version: the test that checks this fails otherwise.
VERSIONS = {
    "narrate-1": "2e1e8a94fc2b72c476019619ee79e3f256f778122e98931d183e5e4c2586b85c",
}

MAX_CHARS = 300      # a longer message is shown cut, and says so


def wording_hash(system: str = SYSTEM, user: str = USER) -> str:
    return hashlib.sha256(f"{system}\x00{user}".encode("utf-8")).hexdigest()


@dataclass
class Prompt:
    person_id: int
    chat_kind: str
    system: str
    user: str
    message_ids: list[int]          # number n in the prompt is message_ids[n - 1]
    version: str = PROMPT_VERSION
    # Number n as the prompt showed it: (speaker, text, the date heading above it).
    lines: tuple[tuple[str, str, str], ...] = ()

    @property
    def shown(self) -> int:
        return len(self.message_ids)

    @property
    def digest(self) -> str:
        """What was asked, exactly: the cache key for the model's answer."""
        return hashlib.sha256(
            f"{self.version}\x00{self.system}\x00{self.user}".encode("utf-8")).hexdigest()


def heading(ts: int) -> str:
    """The date line above each window in the prompt, e.g. "Sat 3 May 2025"."""
    day = datetime.fromtimestamp(ts).astimezone()
    return f"{day:%a} {day.day} {day:%b %Y}"


def _clean(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= MAX_CHARS else flat[:MAX_CHARS - 1].rstrip() + "…"


def _name(conn, person_id: int | None) -> str | None:
    if person_id is None:
        return None
    row = conn.execute("SELECT name FROM persons WHERE id = ?", (person_id,)).fetchone()
    return row[0] if row and row[0] else None


def build(conn: sqlite3.Connection, person_id: int, kind: str) -> Prompt | None:
    """The prompt for one relationship, from its M5 selection. None if it has none."""
    rows = conn.execute(
        "SELECT w.id, w.first_ts, m.id, m.is_from_me, m.text, pm.person_id"
        " FROM selections s JOIN windows w ON w.id = s.window_id"
        " JOIN window_messages wm ON wm.window_id = w.id"
        " JOIN messages m ON m.id = wm.message_id"
        " LEFT JOIN person_messages pm ON pm.message_id = m.id"
        " WHERE s.person_id = ? AND s.chat_kind = ?"
        " ORDER BY w.first_ts, w.id, wm.position", (person_id, kind)).fetchall()
    if not rows:
        return None
    them = _name(conn, person_id)
    who = them or "this person"
    lines: list[str] = []
    ids: list[int] = []
    shown: list[tuple[str, str, str]] = []
    window = day = None
    for window_id, first_ts, message_id, mine, text, author in rows:
        if window_id != window:
            window, day = window_id, heading(first_ts)
            lines.append(("" if not lines else "\n") + day)
        if mine:
            speaker = "you"
        elif kind == "direct" or author == person_id:
            speaker = them or "them"
        else:
            speaker = _name(conn, author) or "someone else"
        ids.append(message_id)
        shown.append((speaker, _clean(text), day))
        lines.append(f"[{len(ids)}] {speaker}: {_clean(text)}")
    where = "in a direct conversation" if kind == "direct" else "in a group chat you are both in"
    user = USER.format(who=who, where=where, messages="\n".join(lines))
    return Prompt(person_id, kind, SYSTEM, user, ids, lines=tuple(shown))
