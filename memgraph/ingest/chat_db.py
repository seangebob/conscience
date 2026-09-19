"""M1 ingestion: the chat.db snapshot becomes memory.db's messages table.

Rebuilt from scratch on every run, inside one transaction, so a failed run
leaves the previous tables intact.

Decisions encoded here (see "Real-data profile" in milestone.md):
- Tapbacks (associated_message_type != 0) and system items (item_type != 0)
  are not messages; they are counted, not ingested.
- Text comes from `text`, falling back to decoding `attributedBody`.
- Some messages lose their chat_message_join row. cache_roomnames is set on
  every group message and on no direct one, so an unlinked message without it
  was direct; its chat is inferred from the sender when that is unambiguous.
- Every message is tagged direct or group; direct messages carry the other
  person's handle as `counterpart`, which is what per-person stats key on.
- chat_handle_join lists only *current* members. Anyone who posted in a chat
  and later left is added to chat_members with is_current = 0, so group
  participation is complete for co-occurrence (M3).
"""

import json
import random
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone

from memgraph.ingest import attributed_body

APPLE_EPOCH = 978_307_200  # 2001-01-01T00:00:00Z as a unix timestamp
STYLE_GROUP, STYLE_DIRECT = 43, 45

SCHEMA = [
    "DROP TABLE IF EXISTS ingest_misses",
    "DROP TABLE IF EXISTS messages",
    "DROP TABLE IF EXISTS chat_members",
    "DROP TABLE IF EXISTS chats",
    """CREATE TABLE chats (
        id          INTEGER PRIMARY KEY,   -- chat.ROWID in the snapshot
        guid        TEXT NOT NULL,
        identifier  TEXT,
        kind        TEXT NOT NULL CHECK (kind IN ('direct', 'group')),
        name        TEXT,                  -- group display name, if set
        service     TEXT
    )""",
    """CREATE TABLE chat_members (
        chat_id  INTEGER NOT NULL REFERENCES chats(id),
        handle   TEXT NOT NULL,            -- raw handle; M2 normalizes
        is_current INTEGER NOT NULL CHECK (is_current IN (0, 1)),  -- 0: posted, since left
        PRIMARY KEY (chat_id, handle)
    )""",
    """CREATE TABLE messages (
        id            INTEGER PRIMARY KEY, -- message.ROWID in the snapshot
        guid          TEXT NOT NULL UNIQUE,
        chat_id       INTEGER REFERENCES chats(id),
        chat_kind     TEXT NOT NULL CHECK (chat_kind IN ('direct', 'group')),
        chat_source   TEXT NOT NULL CHECK (chat_source IN ('linked', 'inferred', 'unlinked')),
        is_from_me    INTEGER NOT NULL CHECK (is_from_me IN (0, 1)),
        sender        TEXT,                -- raw handle; NULL when sent by me
        counterpart   TEXT,                -- direct only: the other person's handle
        ts_unix       INTEGER NOT NULL,
        ts_utc        TEXT NOT NULL,
        service       TEXT,
        text          TEXT,                -- NULL when the message has no text
        text_source   TEXT NOT NULL CHECK (text_source IN ('text', 'attributedBody', 'none')),
        has_attachment INTEGER NOT NULL CHECK (has_attachment IN (0, 1)),
        CHECK (is_from_me = 1 OR sender IS NOT NULL),
        CHECK (chat_kind = 'direct' OR counterpart IS NULL)
    )""",
    "CREATE INDEX messages_ts ON messages (ts_unix)",
    "CREATE INDEX messages_counterpart ON messages (counterpart, ts_unix)",
    "CREATE INDEX messages_chat ON messages (chat_id, ts_unix)",
    """CREATE TABLE ingest_misses (
        message_id INTEGER NOT NULL,
        reason     TEXT NOT NULL CHECK (reason IN
                   ('no_text', 'decode_failed', 'unknown_recipient', 'unknown_sender', 'multi_chat')),
        PRIMARY KEY (message_id, reason)
    )""",
    """CREATE TABLE IF NOT EXISTS ingest_runs (
        run_at          TEXT NOT NULL,
        snapshot_sha256 TEXT,
        report          TEXT NOT NULL     -- JSON counts
    )""",
]

SOURCE_QUERY = """
SELECT m.ROWID AS id, m.guid, m.text, m.attributedBody, m.date, m.is_from_me,
       h.id AS sender, m.service, m.cache_has_attachments, m.cache_roomnames,
       m.associated_message_type, m.item_type,
       (SELECT min(j.chat_id) FROM chat_message_join j WHERE j.message_id = m.ROWID) AS chat_id,
       (SELECT count(*) FROM chat_message_join j WHERE j.message_id = m.ROWID) AS chat_links
FROM message m
LEFT JOIN handle h ON h.ROWID = m.handle_id
ORDER BY m.ROWID
"""


def apple_time_to_unix(value: int) -> int:
    """chat.db dates are seconds since 2001-01-01 in old rows, nanoseconds in new ones.

    Any nanosecond value after 2001-01-01T00:01:40 exceeds 1e11; any seconds
    value before the year 5000 is below it, so magnitude picks the unit.
    """
    seconds = value // 1_000_000_000 if value > 100_000_000_000 else value
    return seconds + APPLE_EPOCH


def unix_to_iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Chat:
    id: int
    kind: str
    service: str | None
    identifier: str | None
    members: list[str] = field(default_factory=list)

    @property
    def counterpart(self) -> str | None:
        if self.kind != "direct":
            return None
        return self.members[0] if len(self.members) == 1 else self.identifier


def _load_chats(src: sqlite3.Connection, dst: sqlite3.Connection) -> tuple[dict[int, Chat], dict[str, int]]:
    members: dict[int, list[str]] = {}
    for chat_id, handle in src.execute(
        "SELECT DISTINCT j.chat_id, h.id FROM chat_handle_join j JOIN handle h ON h.ROWID = j.handle_id"
    ):
        members.setdefault(chat_id, []).append(handle)

    chats: dict[int, Chat] = {}
    by_identifier: dict[str, int] = {}
    for row in src.execute(
        "SELECT ROWID, guid, chat_identifier, style, display_name, service_name FROM chat"
    ):
        chat_id, guid, identifier, style, name, service = row
        mem = sorted(members.get(chat_id, []))
        if style == STYLE_GROUP:
            kind = "group"
        elif style == STYLE_DIRECT:
            kind = "direct"
        else:
            kind = "group" if len(mem) > 1 else "direct"
        chats[chat_id] = Chat(chat_id, kind, service, identifier, mem)
        if identifier:
            by_identifier[identifier] = chat_id
        dst.execute(
            "INSERT INTO chats (id, guid, identifier, kind, name, service) VALUES (?, ?, ?, ?, ?, ?)",
            (chat_id, guid, identifier, kind, name or None, service),
        )
        dst.executemany(
            "INSERT INTO chat_members (chat_id, handle, is_current) VALUES (?, ?, 1)",
            [(chat_id, h) for h in mem],
        )
    return chats, by_identifier


def _direct_chats_by_handle(chats: dict[int, Chat]) -> dict[str, list[Chat]]:
    index: dict[str, list[Chat]] = {}
    for chat in chats.values():
        if chat.counterpart:
            index.setdefault(chat.counterpart, []).append(chat)
    return index


def _infer_direct_chat(sender: str | None, service: str | None,
                       direct_by_handle: dict[str, list[Chat]]) -> Chat | None:
    """The sender's direct chat, when exactly one fits (preferring the same service)."""
    candidates = direct_by_handle.get(sender or "", [])
    same_service = [c for c in candidates if c.service == service]
    if len(same_service) == 1:
        return same_service[0]
    if len(candidates) == 1:
        return candidates[0]
    return None


def ingest(src: sqlite3.Connection, dst: sqlite3.Connection, snapshot_sha256: str | None = None) -> dict:
    """Rebuild memory.db's M1 tables from a chat.db snapshot. Returns the report counts."""
    counts: Counter = Counter()
    dst.isolation_level = None  # explicit transaction below
    dst.execute("BEGIN IMMEDIATE")
    try:
        for stmt in SCHEMA:
            dst.execute(stmt)
        chats, by_identifier = _load_chats(src, dst)
        direct_by_handle = _direct_chats_by_handle(chats)

        rows, misses = [], []
        for r in src.execute(SOURCE_QUERY):
            (mid, guid, raw_text, blob, date, is_from_me, sender, service,
             has_attachment, roomname, assoc_type, item_type, chat_id, chat_links) = r
            counts["source_rows"] += 1
            if assoc_type:
                counts["skipped_tapbacks"] += 1
                continue
            if item_type:
                counts["skipped_system_items"] += 1
                continue

            is_from_me = int(bool(is_from_me))
            sender = None if is_from_me else sender
            if not is_from_me and not sender:
                misses.append((mid, "unknown_sender"))
                counts["skipped_unknown_sender"] += 1
                continue
            if chat_links > 1:
                misses.append((mid, "multi_chat"))

            # Which chat, and is it direct or group?
            # Multiple links are ambiguous: SOURCE_QUERY exposes the minimum ID
            # only for the single-link fast path. Re-resolve ambiguous rows from
            # room name or sender instead of attributing them by ROWID order.
            chat = chats.get(chat_id) if chat_id is not None and chat_links == 1 else None
            if chat is not None:
                source = "linked"
            elif roomname:
                resolved = by_identifier.get(roomname)
                chat = chats.get(resolved) if resolved is not None else None
                source = "inferred" if chat else "unlinked"
            else:
                chat = None if is_from_me else _infer_direct_chat(sender, service, direct_by_handle)
                source = "inferred" if chat else "unlinked"
            kind = chat.kind if chat else ("group" if roomname else "direct")
            counts[f"chat_{source}"] += 1

            counterpart = None
            if kind == "direct":
                counterpart = sender if not is_from_me else (chat.counterpart if chat else None)
                if counterpart is None:
                    misses.append((mid, "unknown_recipient"))

            # Text: the column first, then the archived blob.
            text = attributed_body.clean(raw_text)
            text_source = "text" if text else "none"
            if text is None and blob:
                decoded = attributed_body.decode(blob)
                if decoded is None:
                    misses.append((mid, "decode_failed"))
                text = attributed_body.clean(decoded)
                text_source = "attributedBody" if text else "none"
            counts[f"text_from_{text_source}"] += 1
            has_attachment = int(bool(has_attachment))
            if text is None and not has_attachment:
                misses.append((mid, "no_text"))

            ts = apple_time_to_unix(date or 0)
            rows.append((mid, guid, chat.id if chat else None, kind, source, is_from_me, sender,
                         counterpart, ts, unix_to_iso(ts), service, text, text_source, has_attachment))

        dst.executemany(
            "INSERT INTO messages (id, guid, chat_id, chat_kind, chat_source, is_from_me, sender,"
            " counterpart, ts_unix, ts_utc, service, text, text_source, has_attachment)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        dst.executemany("INSERT OR IGNORE INTO ingest_misses (message_id, reason) VALUES (?, ?)", misses)
        # Former members: posted in the chat but no longer in chat_handle_join.
        dst.execute(
            "INSERT INTO chat_members (chat_id, handle, is_current)"
            " SELECT DISTINCT chat_id, sender, 0 FROM messages"
            " WHERE chat_id IS NOT NULL AND sender IS NOT NULL"
            " AND NOT EXISTS (SELECT 1 FROM chat_members cm"
            "                 WHERE cm.chat_id = messages.chat_id AND cm.handle = messages.sender)"
        )
        counts["former_members_added"] = dst.execute(
            "SELECT count(*) FROM chat_members WHERE is_current = 0").fetchone()[0]

        report = _report(dst, counts)
        dst.execute(
            "INSERT INTO ingest_runs (run_at, snapshot_sha256, report) VALUES (?, ?, ?)",
            (unix_to_iso(int(datetime.now(timezone.utc).timestamp())), snapshot_sha256, json.dumps(report)),
        )
        dst.execute("COMMIT")
    except BaseException:
        dst.execute("ROLLBACK")
        raise
    return report


def _report(dst: sqlite3.Connection, counts: Counter) -> dict:
    q = lambda sql: dst.execute(sql).fetchone()[0]  # noqa: E731
    textable = q("SELECT count(*) FROM messages WHERE has_attachment = 0")
    with_text = q("SELECT count(*) FROM messages WHERE has_attachment = 0 AND text IS NOT NULL")
    report = dict(counts)
    report.update(
        messages=q("SELECT count(*) FROM messages"),
        direct=q("SELECT count(*) FROM messages WHERE chat_kind = 'direct'"),
        group=q("SELECT count(*) FROM messages WHERE chat_kind = 'group'"),
        chats=q("SELECT count(*) FROM chats"),
        text_coverage=round(with_text / textable, 4) if textable else None,
        textable_messages=textable,
        misses={r: n for r, n in dst.execute(
            "SELECT reason, count(*) FROM ingest_misses GROUP BY reason ORDER BY reason")},
        first_message=q("SELECT min(ts_utc) FROM messages"),
        last_message=q("SELECT max(ts_utc) FROM messages"),
    )
    return report


def format_report(report: dict) -> str:
    cov = report.get("text_coverage")
    lines = [
        f"source rows            {report.get('source_rows', 0):>7,}",
        f"  tapbacks skipped     {report.get('skipped_tapbacks', 0):>7,}",
        f"  system items skipped {report.get('skipped_system_items', 0):>7,}",
        f"messages ingested      {report['messages']:>7,}   (direct {report['direct']:,}, group {report['group']:,})",
        f"  chat linked          {report.get('chat_linked', 0):>7,}",
        f"  chat inferred        {report.get('chat_inferred', 0):>7,}",
        f"  chat unlinked        {report.get('chat_unlinked', 0):>7,}",
        f"  text from column     {report.get('text_from_text', 0):>7,}",
        f"  text from blob       {report.get('text_from_attributedBody', 0):>7,}",
        f"  no text              {report.get('text_from_none', 0):>7,}",
        f"former chat members    {report.get('former_members_added', 0):>7,}   (posted, then left; kept for M3)",
        f"text coverage (non-attachment): "
        + (f"{cov:.2%} of {report['textable_messages']:,}" if cov is not None else "n/a")
        + ("   [target >= 98%: N/A]" if cov is None else
           "   [target >= 98%: PASS]" if cov >= 0.98 else
           "   [target >= 98%: FAIL]"),
        f"misses: {report['misses'] or 'none'}",
        f"span: {report['first_message']} .. {report['last_message']}",
    ]
    return "\n".join(lines)


def spot_check(dst: sqlite3.Connection, n: int = 10, seed: int | None = None) -> list[sqlite3.Row]:
    """n messages spread across years, for comparing against the Messages app.

    Shows message text: meant to be run by the owner in their own terminal.
    """
    dst.row_factory = sqlite3.Row
    years = [r[0] for r in dst.execute(
        "SELECT DISTINCT substr(ts_utc, 1, 4) FROM messages WHERE text IS NOT NULL ORDER BY 1")]
    rng = random.Random(seed)
    pools: dict[str, list[sqlite3.Row]] = {}
    for year in years:
        rows = dst.execute(
            "SELECT m.id, m.ts_unix, m.ts_utc, m.chat_kind, m.is_from_me, m.sender, m.counterpart,"
            " c.name AS chat_name, m.text FROM messages m LEFT JOIN chats c ON c.id = m.chat_id"
            " WHERE m.text IS NOT NULL AND substr(m.ts_utc, 1, 4) = ?", (year,)).fetchall()
        rng.shuffle(rows)
        pools[year] = rows

    picked: list[sqlite3.Row] = []
    while len(picked) < n:
        added = False
        for year in years:
            if pools[year] and len(picked) < n:
                picked.append(pools[year].pop())
                added = True
        if not added:
            break
    return sorted(picked, key=lambda r: r["ts_unix"])
