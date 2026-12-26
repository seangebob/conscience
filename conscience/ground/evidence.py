# M7: each kept sentence with its cited messages, exactly as the narrator saw them. Keys are stable
# across rebuilds, so labels are not lost.

import hashlib
import json
import sqlite3
from dataclasses import dataclass

from conscience.narrate.prompt import _clean, _name, heading


@dataclass(frozen=True)
class Cited:
    number: int        # as the prompt numbered it
    speaker: str
    text: str
    day: str = ""      # the date heading the prompt showed above it


@dataclass(frozen=True)
class Claim:
    person_id: int
    chat_kind: str
    position: int
    text: str
    key: str
    cited: tuple[Cited, ...]
    current: bool = True   # its cited messages still read as the narrator saw them

    @property
    def evidence(self) -> str:
        """The cited messages, one per line, speaker first: what tier 1 embeds."""
        return "\n".join(f"{c.speaker}: {c.text}" for c in self.cited)

    def shown(self, indent: str = "") -> str:
        """The cited messages as the prompt showed them: numbered, under their date."""
        lines, day = [], None
        for c in self.cited:
            if c.day != day:
                day = c.day
                lines.append(f"{indent}{day}")
            lines.append(f"{indent}[{c.number}] {c.speaker}: {c.text}")
        return "\n".join(lines)


def claim_key(text: str, sources: list[tuple[str, str]]) -> str:
    return hashlib.sha256(
        json.dumps([text, sorted(sources)], ensure_ascii=False).encode("utf-8")).hexdigest()


def _speaker(kind: str, person_id: int, mine, author, names: dict) -> str:
    """The prompt's rule for who said it, kept in step with narrate/prompt.py."""
    if mine:
        return "you"
    if kind == "direct" or author == person_id:
        return names.get(person_id) or "them"
    return names.get(author) or "someone else"


def claims(conn: sqlite3.Connection) -> list[Claim]:
    # Every kept sentence, in narration order, with what it cites.
    rows = conn.execute(
        "SELECT person_id, chat_kind, position, text, cited_message_ids FROM claims"
        " ORDER BY person_id, chat_kind, position").fetchall()
    if not rows:
        return []
    kept = {r[1] for r in conn.execute("PRAGMA table_info(narration_messages)")}
    saved = "nm.speaker, nm.text, nm.day" if {"speaker", "text", "day"} <= kept \
        else "NULL, NULL, NULL"
    names = {pid: name for pid, name in conn.execute("SELECT id, name FROM persons") if name}
    shown: dict[tuple, tuple] = {}
    for pid, kind, mid, *rest in conn.execute(
            "SELECT nm.person_id, nm.chat_kind, nm.message_id, nm.number, " + saved + ","
            " m.source, m.source_id, m.is_from_me, m.text, pm.person_id, m.ts_unix"
            " FROM narration_messages nm JOIN messages m ON m.id = nm.message_id"
            " LEFT JOIN person_messages pm ON pm.message_id = m.id"):
        shown.setdefault((pid, kind, mid), tuple(rest))
    # Narrations from before the shown lines were kept: each message's window
    # start, all in one query rather than one per citation.
    starts = _window_starts(conn) if any(r[2] is None for r in shown.values()) else {}
    out = []
    for person_id, kind, position, text, raw in rows:
        cited, sources, current = [], [], True
        for message_id in json.loads(raw):
            (number, speaker, said, day, source, source_id, mine, body, author,
             ts) = shown[(person_id, kind, message_id)]
            now = (_speaker(kind, person_id, mine, author, names), _clean(body or ""))
            if said is None:                      # narrated before the lines were kept
                speaker, said = now
                day = heading(starts.get((person_id, kind, message_id)) or ts)
            current = current and (speaker, said) == now
            cited.append(Cited(number, speaker, said, day))
            sources.append((source, source_id))
        out.append(Claim(person_id, kind, position, text, claim_key(text, sources),
                         tuple(cited), current))
    return out


def _window_starts(conn: sqlite3.Connection) -> dict[tuple, int]:
    # For narrations from before the shown lines were kept: the start of the earliest window each
    # message was shown in.
    return {(p, k, m): ts for p, k, m, ts in conn.execute(
        "SELECT s.person_id, s.chat_kind, wm.message_id, min(w.first_ts) FROM selections s"
        " JOIN window_messages wm ON wm.window_id = s.window_id"
        " JOIN windows w ON w.id = s.window_id GROUP BY 1, 2, 3")}
