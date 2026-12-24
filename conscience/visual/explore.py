"""The message explorer's data: every message, by conversation, in chunks.

Written only when asked (`conscience visual --messages`): it is the whole
history, far more than the graph page shows. The page loads a chunk when a
conversation or a search needs it, and draws a page of messages at a time, so
300,000 messages are never parsed or drawn at once.

A conversation is a chat as the source recorded it. Messages the source left
without one keep the distinction they have: a direct message is filed under
its counterpart's handle, a group message under "group messages without a
chat", and one you sent with no recipient recorded under that. Who a message
is with is person_messages' answer — the one scripts/messages.py filters by —
so a person's filter in the page returns what `--person` does in the terminal.
A handle no one was resolved to stays a handle: it is shown, never guessed.

Each message is a row: [id, ts_unix, from_me, sender, text, with, attachment].
`sender` is a person's id, or the raw handle when it resolved to no one, or
null for yours; `with` is person_messages' person (null where it has none);
`text` is null when the message has none. Text is kept exactly: line breaks,
emoji and every other character.
"""

import json
import sqlite3
from collections import defaultdict

from conscience.messages import fold_table

CHUNK = 5000              # messages a file: a few hundred KB, loaded when needed


def _tables(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}


def _handle_people(conn, tables: set[str]) -> dict[tuple[str, str], int]:
    """{(source, raw handle): person id}, the joins person_messages makes."""
    if not {"handle_keys", "person_handles"} <= tables:
        return {}
    return {(source, raw): pid for source, raw, pid in conn.execute(
        "SELECT h.source, h.raw, ph.person_id FROM handles h"
        " JOIN handle_keys k ON k.handle_id = h.id JOIN person_handles ph ON ph.key = k.key")}


def _people(conn, tables: set[str]) -> list[list]:
    """[id, name, kind, is_self, [handle keys]] for everyone resolved."""
    if not {"persons", "person_handles"} <= tables:
        return []
    keys = defaultdict(list)
    for pid, key in conn.execute("SELECT person_id, key FROM person_handles ORDER BY key"):
        keys[pid].append(key)
    return [[pid, name, kind, is_self, keys.get(pid, [])] for pid, name, kind, is_self in conn.execute(
        "SELECT id, name, kind, is_self FROM persons ORDER BY id")]


def build(conn: sqlite3.Connection) -> tuple[dict, list[list]]:
    """(index, chunks): what messages.js and each messages-NNNN.js hold."""
    tables = _tables(conn)
    if "messages" not in tables:
        rows = []
    else:
        rows = conn.execute(
            "SELECT id, source, chat_id, chat_kind, is_from_me, sender, counterpart, ts_unix, text,"
            " has_attachment FROM messages").fetchall()
    who = _handle_people(conn, tables)
    people = _people(conn, tables)
    is_self = {p[0] for p in people if p[3]}
    chats = {cid: (kind, name, transport, ident) for cid, kind, name, transport, ident in conn.execute(
        "SELECT id, kind, name, transport, identifier FROM chats")} if "chats" in tables else {}
    by_raw = {raw: pid for (_, raw), pid in who.items()}
    members = defaultdict(set)
    if "chat_members" in tables:
        for cid, handle in conn.execute("SELECT chat_id, handle FROM chat_members"):
            if handle in by_raw:
                members[cid].add(by_raw[handle])

    grouped = defaultdict(list)
    for mid, source, chat_id, kind, mine, sender, counterpart, ts, text, attach in rows:
        if chat_id is not None:
            key = ("chat", chat_id)
        elif kind == "direct" and counterpart is not None:
            key = ("direct", source, counterpart)
        elif kind == "direct":
            key = ("norecipient",)
        else:
            key = ("nogroup",)
        party = counterpart if counterpart is not None else sender
        row = [mid, ts, mine, None if mine else who.get((source, sender), sender), text,
               who.get((source, party)) if party is not None else None, attach]
        grouped[key].append(row)

    conversations, messages = [], []
    for key, convo in grouped.items():
        convo.sort(key=lambda r: (r[1], r[0]))
        pids = {r[5] for r in convo if r[5] is not None} | {r[3] for r in convo if isinstance(r[3], int)}
        handles = sorted({r[3] for r in convo if isinstance(r[3], str)})
        entry = {"key": key[0], "kind": "group" if key[0] == "nogroup" else "direct",
                 "name": None, "transport": None, "via": None}
        if key[0] == "chat":
            kind, name, transport, ident = chats.get(key[1], ("direct", None, None, None))
            # A direct chat's handle tells one person's chats apart: their number, their email.
            entry.update(kind=kind, name=name, transport=transport, via=ident if kind == "direct" else None)
            pids |= members[key[1]]
        elif key[0] == "direct" and not pids:
            handles = sorted(set(handles) | {key[2]})
        entry.update(people=sorted(pids - is_self), handles=handles, count=len(convo),
                     first=convo[0][1], last=convo[-1][1])
        conversations.append((entry, convo))
    conversations.sort(key=lambda c: (-c[0]["last"], c[0]["key"], c[1][0][0]))

    for entry, convo in conversations:
        entry["start"] = len(messages)
        messages.extend(convo)
    offset = {r[0]: i for i, r in enumerate(messages)}
    cited = {}
    if "claims" in tables:
        for (raw,) in conn.execute("SELECT cited_message_ids FROM claims"):
            for mid in json.loads(raw):
                if mid in offset:
                    cited[str(mid)] = offset[mid]
    index = {"chunk": CHUNK, "chunks": -(-len(messages) // CHUNK), "total": len(messages),
             "people": people, "conversations": [e for e, _ in conversations], "cited": cited,
             "fold": fold_table()}
    return index, [messages[i:i + CHUNK] for i in range(0, len(messages), CHUNK)]


def chunk_name(n: int) -> str:
    return f"messages-{n:04d}.js"
