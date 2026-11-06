"""M7: each kept sentence, with the messages it cites, as the narrator saw them.

Every tier of the check reads the same thing: the sentence, and its cited
messages rendered exactly as the prompt showed them — the same number, the
same speaker ("you", their name, or someone else's), the same cut. Checking a
sentence against text the model was never shown would measure the renderer,
not the model.

A claim's `key` is stable across rebuilds: the sentence and the source's own
ids for the messages it cites. Message ids are handed out afresh by every
`ingest`, so a key built on them would orphan the owner's labels each time.
"""

import hashlib
import json
import sqlite3
from dataclasses import dataclass

from memgraph.narrate.prompt import _clean, _name


@dataclass(frozen=True)
class Cited:
    number: int        # as the prompt numbered it
    speaker: str
    text: str


@dataclass(frozen=True)
class Claim:
    person_id: int
    chat_kind: str
    position: int
    text: str
    key: str
    cited: tuple[Cited, ...]

    @property
    def evidence(self) -> str:
        """The cited messages, one per line, speaker first — what the sentence is checked against."""
        return "\n".join(f"{c.speaker}: {c.text}" for c in self.cited)


def claim_key(text: str, sources: list[tuple[str, str]]) -> str:
    return hashlib.sha256(
        json.dumps([text, sorted(sources)], ensure_ascii=False).encode("utf-8")).hexdigest()


def claims(conn: sqlite3.Connection) -> list[Claim]:
    """Every kept sentence, in narration order, with what it cites."""
    out = []
    for person_id, kind, position, text, raw in conn.execute(
            "SELECT person_id, chat_kind, position, text, cited_message_ids FROM claims"
            " ORDER BY person_id, chat_kind, position").fetchall():
        them = _name(conn, person_id)
        cited, sources = [], []
        for message_id in json.loads(raw):
            number, source, source_id, mine, body, author = conn.execute(
                "SELECT nm.number, m.source, m.source_id, m.is_from_me, m.text, pm.person_id"
                " FROM narration_messages nm JOIN messages m ON m.id = nm.message_id"
                " LEFT JOIN person_messages pm ON pm.message_id = m.id"
                " WHERE nm.person_id = ? AND nm.chat_kind = ? AND nm.message_id = ?",
                (person_id, kind, message_id)).fetchone()
            # The prompt's rule for who said it, kept in step with narrate/prompt.py.
            if mine:
                speaker = "you"
            elif kind == "direct" or author == person_id:
                speaker = them or "them"
            else:
                speaker = _name(conn, author) or "someone else"
            cited.append(Cited(number, speaker, _clean(body or "")))
            sources.append((source, source_id))
        out.append(Claim(person_id, kind, position, text, claim_key(text, sources),
                         tuple(cited)))
    return out
