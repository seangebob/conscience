"""Write canonical records from any source into memory.db.

Source-neutral by construction: this module never reads chat.db. Message and
chat identity is `(source, source_id)`, so a second source (an iPhone backup,
WhatsApp, Signal) can be added without renumbering anything or touching M2-M8.

Rebuilt from scratch on every run, inside one transaction, so a failed run
leaves the previous tables intact.
"""

import json
import random
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from typing import Iterable

from conscience.db import sql_values
from conscience.derived import DERIVED_OBJECTS
from conscience.sources.base import (
    CHAT_KINDS, CHAT_LINKS, MISS_REASONS, TEXT_SOURCES, Source,
)

# Bump whenever the tables below change shape. memory.db is entirely derived,
# so an older layout is dropped and rebuilt rather than migrated.
SCHEMA_VERSION = 4
DERIVED_TABLES = (tuple(name for _, name in DERIVED_OBJECTS)
                  + ("resolution_inputs", "merge_suggestions", "person_reciprocity", "person_handles", "persons",
                     "contact_handles", "contacts", "handle_keys",
                     "ingest_misses", "messages", "chat_members", "chats", "handles",
                     "ingest_runs"))

SCHEMA = [
    # Everything downstream is derived from these messages and cannot outlive a
    # re-ingest: message ids are handed out afresh here, which turns every
    # stored piece of evidence into a pointer at the wrong message.
    *(f"DROP {kind.upper()} IF EXISTS {name}" for kind, name in DERIVED_OBJECTS),
    "DROP TABLE IF EXISTS resolution_inputs",
    "DROP TABLE IF EXISTS merge_suggestions",
    "DROP TABLE IF EXISTS person_reciprocity",
    "DROP VIEW IF EXISTS person_messages",
    "DROP TABLE IF EXISTS person_handles",
    "DROP TABLE IF EXISTS persons",
    "DROP TABLE IF EXISTS contact_handles",
    "DROP TABLE IF EXISTS contacts",
    "DROP TABLE IF EXISTS handle_keys",
    "DROP TABLE IF EXISTS ingest_misses",
    "DROP TABLE IF EXISTS handles",
    "DROP TABLE IF EXISTS messages",
    "DROP TABLE IF EXISTS chat_members",
    "DROP TABLE IF EXISTS chats",
    f"""CREATE TABLE chats (
        id          INTEGER PRIMARY KEY,   -- ours, stable within memory.db
        source      TEXT NOT NULL,         -- which reader produced this
        source_id   TEXT NOT NULL,         -- the source's own id for the chat
        guid        TEXT,
        identifier  TEXT,
        kind        TEXT NOT NULL CHECK (kind IN {sql_values(CHAT_KINDS)}),
        name        TEXT,                  -- group display name, if set
        transport   TEXT,                  -- iMessage, SMS, RCS, ...
        UNIQUE (source, source_id)
    )""",
    """CREATE TABLE chat_members (
        chat_id    INTEGER NOT NULL REFERENCES chats(id),
        handle     TEXT NOT NULL,          -- globally meaningful; M2 normalizes
        is_current INTEGER NOT NULL CHECK (is_current IN (0, 1)),  -- 0: posted, since left
        PRIMARY KEY (chat_id, handle)
    )""",
    """CREATE TABLE handles (
        id        INTEGER PRIMARY KEY,
        source    TEXT NOT NULL,
        raw       TEXT NOT NULL,          -- exactly as the source stores it
        region    TEXT,                   -- ISO country hint for parsing local numbers
        transport TEXT,
        is_self   INTEGER NOT NULL DEFAULT 0 CHECK (is_self IN (0, 1)),  -- the owner's own
        UNIQUE (source, raw)
    )""",
    f"""CREATE TABLE messages (
        id            INTEGER PRIMARY KEY,
        source        TEXT NOT NULL,
        source_id     TEXT NOT NULL,
        chat_id       INTEGER REFERENCES chats(id),
        chat_kind     TEXT NOT NULL CHECK (chat_kind IN {sql_values(CHAT_KINDS)}),
        chat_link     TEXT NOT NULL CHECK (chat_link IN {sql_values(CHAT_LINKS)}),
        is_from_me    INTEGER NOT NULL CHECK (is_from_me IN (0, 1)),
        sender        TEXT,                -- NULL when sent by me
        counterpart   TEXT,                -- direct only: the other person's handle
        ts_unix       INTEGER NOT NULL,
        ts_utc        TEXT NOT NULL,
        transport     TEXT,
        text          TEXT,                -- NULL when the message has no text
        text_source   TEXT NOT NULL CHECK (text_source IN {sql_values(TEXT_SOURCES)}),
        has_attachment INTEGER NOT NULL CHECK (has_attachment IN (0, 1)),
        UNIQUE (source, source_id),
        CHECK (is_from_me = 1 OR sender IS NOT NULL),
        CHECK (chat_kind = 'direct' OR counterpart IS NULL)
    )""",
    "CREATE INDEX messages_ts ON messages (ts_unix)",
    "CREATE INDEX messages_counterpart ON messages (counterpart, ts_unix)",
    "CREATE INDEX messages_chat ON messages (chat_id, ts_unix)",
    f"""CREATE TABLE ingest_misses (
        source     TEXT NOT NULL,
        source_id  TEXT NOT NULL,          -- set even for rows that were skipped
        message_id INTEGER REFERENCES messages(id),   -- NULL when skipped
        reason     TEXT NOT NULL CHECK (reason IN {sql_values(MISS_REASONS)}),
        PRIMARY KEY (source, source_id, reason)
    )""",
    """CREATE TABLE IF NOT EXISTS ingest_runs (
        run_at          TEXT NOT NULL,
        sources         TEXT NOT NULL,
        snapshot_sha256 TEXT,
        report          TEXT NOT NULL      -- JSON counts
    )""",
]


def unix_to_iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ingest(sources: Source | Iterable[Source], dst: sqlite3.Connection,
           snapshot_sha256: str | None = None) -> dict:
    """Rebuild memory.db's M1 tables from one or more sources."""
    # One source, or any iterable of them. A generator has to be drawn out here:
    # the sources are named in the run record before any of them is read.
    sources = [sources] if isinstance(sources, Source) else list(sources)
    counts: Counter = Counter()
    dst.isolation_level = None  # explicit transaction below
    dst.execute("BEGIN IMMEDIATE")
    try:
        if dst.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
            for table in DERIVED_TABLES:
                dst.execute(f"DROP TABLE IF EXISTS {table}")
            dst.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        for stmt in SCHEMA:
            dst.execute(stmt)
        for source in sources:
            _write_source(source, dst, counts)
        report = _report(dst, counts, [s.name for s in sources])
        dst.execute(
            "INSERT INTO ingest_runs (run_at, sources, snapshot_sha256, report) VALUES (?, ?, ?, ?)",
            (unix_to_iso(int(datetime.now(timezone.utc).timestamp())),
             ",".join(s.name for s in sources), snapshot_sha256, json.dumps(report)),
        )
        dst.execute("COMMIT")
    except BaseException:
        dst.execute("ROLLBACK")
        raise
    return report


def _write_source(source: Source, dst: sqlite3.Connection, counts: Counter) -> None:
    data = source.read()
    counts.update(data.counts)

    chat_ids: dict[str, int] = {}
    for chat in data.chats:
        cur = dst.execute(
            "INSERT INTO chats (source, source_id, guid, identifier, kind, name, transport)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (source.name, chat.source_id, chat.guid, chat.identifier, chat.kind,
             chat.name, chat.transport))
        chat_ids[chat.source_id] = cur.lastrowid
        dst.executemany(
            "INSERT OR IGNORE INTO chat_members (chat_id, handle, is_current) VALUES (?, ?, 1)",
            [(cur.lastrowid, h) for h in chat.members])

    for handle in data.handles:
        dst.execute(
            "INSERT OR IGNORE INTO handles (source, raw, region, transport) VALUES (?, ?, ?, ?)",
            (source.name, handle.raw, handle.region, handle.transport))

    for raw in data.self_handles:
        dst.execute(
            "INSERT INTO handles (source, raw, is_self) VALUES (?, ?, 1)"
            " ON CONFLICT (source, raw) DO UPDATE SET is_self = 1", (source.name, raw))

    for message in data.messages:
        chat_id = chat_ids.get(message.chat_source_id) if message.chat_source_id else None
        cur = dst.execute(
            "INSERT INTO messages (source, source_id, chat_id, chat_kind, chat_link, is_from_me,"
            " sender, counterpart, ts_unix, ts_utc, transport, text, text_source, has_attachment)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (source.name, message.source_id, chat_id, message.chat_kind, message.chat_link,
             int(message.is_from_me), message.sender, message.counterpart, message.ts_unix,
             unix_to_iso(message.ts_unix), message.transport, message.text,
             message.text_source, int(message.has_attachment)))
        dst.executemany(
            "INSERT OR IGNORE INTO ingest_misses (source, source_id, message_id, reason)"
            " VALUES (?, ?, ?, ?)",
            [(source.name, message.source_id, cur.lastrowid, reason) for reason in message.misses])

    dst.executemany(
        "INSERT OR IGNORE INTO ingest_misses (source, source_id, message_id, reason)"
        " VALUES (?, ?, NULL, ?)",
        [(source.name, sid, reason) for sid, reason in data.skipped])

    # Former members: posted in the chat but no longer listed as members.
    dst.execute(
        "INSERT OR IGNORE INTO chat_members (chat_id, handle, is_current)"
        " SELECT DISTINCT chat_id, sender, 0 FROM messages"
        " WHERE source = ? AND chat_id IS NOT NULL AND sender IS NOT NULL"
        " AND NOT EXISTS (SELECT 1 FROM chat_members cm"
        "                 WHERE cm.chat_id = messages.chat_id AND cm.handle = messages.sender)",
        (source.name,))
    # Handles seen only in messages or membership (e.g. a chat identifier used
    # as a fallback recipient) still need a row, with no region hint.
    dst.execute(
        "INSERT OR IGNORE INTO handles (source, raw) "
        " SELECT ?, h FROM ("
        "   SELECT sender AS h FROM messages WHERE source = ? AND sender IS NOT NULL"
        "   UNION SELECT counterpart FROM messages WHERE source = ? AND counterpart IS NOT NULL"
        "   UNION SELECT cm.handle FROM chat_members cm JOIN chats c ON c.id = cm.chat_id"
        "          WHERE c.source = ?)",
        (source.name, source.name, source.name, source.name))
    counts["handles"] = dst.execute(
        "SELECT count(*) FROM handles WHERE source = ?", (source.name,)).fetchone()[0]
    counts["self_handles"] = dst.execute(
        "SELECT count(*) FROM handles WHERE source = ? AND is_self = 1", (source.name,)).fetchone()[0]
    counts["former_members_added"] = dst.execute(
        "SELECT count(*) FROM chat_members WHERE is_current = 0").fetchone()[0]


def _report(dst: sqlite3.Connection, counts: Counter, sources: list[str]) -> dict:
    q = lambda sql: dst.execute(sql).fetchone()[0]  # noqa: E731
    textable = q("SELECT count(*) FROM messages WHERE has_attachment = 0")
    with_text = q("SELECT count(*) FROM messages WHERE has_attachment = 0 AND text IS NOT NULL")
    report = dict(counts)
    report.update(
        sources=sources,
        messages=q("SELECT count(*) FROM messages"),
        direct=q("SELECT count(*) FROM messages WHERE chat_kind = 'direct'"),
        group=q("SELECT count(*) FROM messages WHERE chat_kind = 'group'"),
        chats=q("SELECT count(*) FROM chats"),
        handles=q("SELECT count(*) FROM handles"),
        self_handles=q("SELECT count(*) FROM handles WHERE is_self = 1"),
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
        f"sources               {', '.join(report.get('sources', [])) or '-':>7}",
        f"source rows            {report.get('source_rows', 0):>7,}",
        f"  tapbacks skipped     {report.get('skipped_tapbacks', 0):>7,}",
        f"  system items skipped {report.get('skipped_system_items', 0):>7,}",
        f"  undated, skipped     {report.get('skipped_no_timestamp', 0):>7,}",
        f"messages ingested      {report['messages']:>7,}   (direct {report['direct']:,}, group {report['group']:,})",
        f"  chat linked          {report.get('chat_linked', 0):>7,}",
        f"  chat inferred        {report.get('chat_inferred', 0):>7,}",
        f"  chat unlinked        {report.get('chat_unlinked', 0):>7,}",
        f"  text from column     {report.get('text_from_text', 0):>7,}",
        f"  text from blob       {report.get('text_from_attributedBody', 0):>7,}",
        f"  no text              {report.get('text_from_none', 0):>7,}",
        f"handles                {report.get('handles', 0):>7,}"
        f"   ({report.get('self_handles', 0)} your own)",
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
    """n messages spread across years, for comparing against the source app.

    Shows message text: meant to be run by the owner in their own terminal.
    """
    dst.row_factory = sqlite3.Row
    years = [r[0] for r in dst.execute(
        "SELECT DISTINCT substr(ts_utc, 1, 4) FROM messages WHERE text IS NOT NULL ORDER BY 1")]
    rng = random.Random(seed)
    pools: dict[str, list[sqlite3.Row]] = {}
    for year in years:
        rows = dst.execute(
            "SELECT m.id, m.source, m.source_id, m.ts_unix, m.ts_utc, m.chat_kind, m.is_from_me,"
            " m.sender, m.counterpart, c.name AS chat_name, m.text"
            " FROM messages m LEFT JOIN chats c ON c.id = m.chat_id"
            " WHERE m.text IS NOT NULL AND substr(m.ts_utc, 1, 4) = ?"
            # The shuffle below is seeded, so it is only reproducible if what
            # goes into it is. Row order without ORDER BY is SQLite's choice.
            " ORDER BY m.ts_unix, m.id", (year,)).fetchall()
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
