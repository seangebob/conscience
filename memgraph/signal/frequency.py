"""M4.1: weekly message counts per relationship, zero-filled across the corpus.

The zeros are the point. A relationship that ran hot for a year and stopped
looks identical to one that is still going, if you only count the weeks that
have messages in them — so every series spans the whole corpus, and a week
with nothing in it says so explicitly.

Two rules carried in from earlier milestones, both of which would be easy to
lose here:

  Direct and group traffic are separate series, never summed. A group message
  is not a message to any one person; adding the two would let a busy group
  chat make an acquaintance look like a close friend (M3).

  Where M2 recorded that your side of a relationship was lost, the series is
  built but its direction is marked unusable. The volume is real; which way it
  flowed is not (M2.3).

Eligibility is a gate, not a filter: everyone gets a row saying whether they
qualify and why not. A relationship excluded for the wrong reason is invisible
otherwise.
"""

import sqlite3
from collections import Counter
from datetime import datetime, timedelta, timezone

from memgraph.db import sql_values
from memgraph.signal import drop_signal
from memgraph.sources.base import CHAT_KINDS

WEEK = 604_800
MIN_MESSAGES = 50        # below this there is no pace, only events
MIN_ACTIVE_WEEKS = 12    # 50 messages in a fortnight is a burst, not a shape

DIRECT, GROUP = "direct", "group"

SCHEMA = [
    f"""CREATE TABLE relationships (
        person_id       INTEGER NOT NULL REFERENCES persons(id),
        chat_kind       TEXT NOT NULL CHECK (chat_kind IN {sql_values(CHAT_KINDS)}),
        messages        INTEGER NOT NULL,
        from_me         INTEGER NOT NULL,   -- always 0 for group: see the module docstring
        active_weeks    INTEGER NOT NULL,
        first_ts        INTEGER,
        last_ts         INTEGER,
        eligible        INTEGER NOT NULL CHECK (eligible IN (0, 1)),
        excluded_for    TEXT,               -- NULL when eligible
        -- NULL for a group, where direction is not a question that applies:
        -- a group message is addressed to the room. 0 means it applies and
        -- the answer was lost. Conflating the two would read as a loss.
        direction_known INTEGER CHECK (direction_known IN (0, 1)),
        PRIMARY KEY (person_id, chat_kind),
        CHECK ((eligible = 1) = (excluded_for IS NULL)),
        CHECK ((chat_kind = 'group') = (direction_known IS NULL))
    )""",
    "CREATE INDEX relationships_eligible ON relationships (eligible, messages)",
    # One row per week of the whole corpus, for every eligible relationship.
    # The weeks with nothing in them are written down on purpose.
    """CREATE TABLE relationship_weeks (
        person_id  INTEGER NOT NULL,
        chat_kind  TEXT NOT NULL,
        week       INTEGER NOT NULL,        -- 0 is the corpus's first week
        week_start INTEGER NOT NULL,        -- Monday 00:00 UTC, as unix time
        messages   INTEGER NOT NULL,
        from_me    INTEGER NOT NULL,
        PRIMARY KEY (person_id, chat_kind, week),
        FOREIGN KEY (person_id, chat_kind) REFERENCES relationships (person_id, chat_kind)
    )""",
    "CREATE INDEX relationship_weeks_span ON relationship_weeks (week)",
]


def week_origin(ts: int) -> int:
    """Monday 00:00 UTC of the week containing `ts`.

    Aligning to a calendar week rather than to the first message means week
    boundaries mean the same thing for every person, and a printed date is a
    date someone can look up.
    """
    day = datetime.fromtimestamp(ts, timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0)
    return int((day - timedelta(days=day.weekday())).timestamp())


def corpus_span(conn: sqlite3.Connection) -> tuple[int, int] | None:
    """The first and last week index of the whole corpus, or None if empty."""
    row = conn.execute("SELECT min(ts_unix), max(ts_unix) FROM messages").fetchone()
    if row is None or row[0] is None:
        return None
    origin = week_origin(row[0])
    return origin, (row[1] - origin) // WEEK


def exclusion(kind: str, messages: int, active_weeks: int) -> str | None:
    """Why this relationship has no shape — or None if it does."""
    if messages < MIN_MESSAGES:
        return "too_few_messages"
    if active_weeks < MIN_ACTIVE_WEEKS:
        return "too_short_a_burst"
    return None


def build_series(conn: sqlite3.Connection, *, manage_transaction: bool = True) -> dict:
    """Rebuild relationships and their weekly counts from M2's attribution."""
    span = corpus_span(conn)
    counts: Counter = Counter()
    if manage_transaction:
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
    try:
        drop_signal(conn)
        for stmt in SCHEMA:
            conn.execute(stmt)
        if span is not None:
            counts.update(_write(conn, *span))
        report = _report(conn, counts, span)
        if manage_transaction:
            conn.execute("COMMIT")
    except BaseException:
        if manage_transaction:
            conn.execute("ROLLBACK")
        raise
    return report


def _write(conn: sqlite3.Connection, origin: int, last_week: int) -> Counter:
    counts: Counter = Counter()
    # Direction is only meaningful in a direct chat, and only where M2 found
    # your side of it intact.
    known = {row[0]: row[1] for row in conn.execute(
        "SELECT person_id, sent_complete FROM person_reciprocity")}

    weeks: dict[tuple[int, str, int], list[int]] = {}
    totals: dict[tuple[int, str], list[int]] = {}
    for person_id, chat_kind, ts, is_from_me in conn.execute(
        "SELECT pm.person_id, pm.chat_kind, pm.ts_unix, pm.is_from_me"
        " FROM person_messages pm JOIN persons p ON p.id = pm.person_id"
        " WHERE p.kind = 'person' AND p.is_self = 0 ORDER BY pm.ts_unix, pm.message_id"
    ):
        week = (ts - origin) // WEEK
        cell = weeks.setdefault((person_id, chat_kind, week), [0, 0])
        cell[0] += 1
        cell[1] += is_from_me
        total = totals.setdefault((person_id, chat_kind), [0, 0, ts, ts])
        total[0] += 1
        total[1] += is_from_me
        total[3] = ts

    active = Counter((person_id, kind) for person_id, kind, _ in weeks)
    for (person_id, kind), (messages, from_me, first_ts, last_ts) in totals.items():
        why = exclusion(kind, messages, active[(person_id, kind)])
        counts[why or "eligible"] += 1
        conn.execute(
            "INSERT INTO relationships (person_id, chat_kind, messages, from_me, active_weeks,"
            " first_ts, last_ts, eligible, excluded_for, direction_known)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (person_id, kind, messages, from_me, active[(person_id, kind)], first_ts, last_ts,
             int(why is None), why,
             int(bool(known.get(person_id, 1))) if kind == DIRECT else None))
        if why is not None:
            continue
        # Zero-fill: every week of the corpus, including the empty ones.
        conn.executemany(
            "INSERT INTO relationship_weeks (person_id, chat_kind, week, week_start,"
            " messages, from_me) VALUES (?, ?, ?, ?, ?, ?)",
            [(person_id, kind, week, origin + week * WEEK,
              *weeks.get((person_id, kind, week), (0, 0)))
             for week in range(last_week + 1)])
        counts["weeks_written"] += last_week + 1
    return counts


def _report(conn: sqlite3.Connection, counts: Counter, span) -> dict:
    q = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "corpus_weeks": (span[1] + 1) if span else 0,
        "relationships": q("SELECT count(*) FROM relationships"),
        "eligible": q("SELECT count(*) FROM relationships WHERE eligible = 1"),
        "eligible_direct": q("SELECT count(*) FROM relationships"
                             " WHERE eligible = 1 AND chat_kind = 'direct'"),
        "eligible_group": q("SELECT count(*) FROM relationships"
                            " WHERE eligible = 1 AND chat_kind = 'group'"),
        "direction_unusable": q("SELECT count(*) FROM relationships"
                                " WHERE eligible = 1 AND direction_known = 0"),
        "excluded": {reason: n for reason, n in sorted(counts.items())
                     if reason not in ("eligible", "weeks_written")},
        "weeks_written": counts["weeks_written"],
        "median_active": q("""SELECT coalesce(avg(active_weeks), 0) FROM (
            SELECT active_weeks FROM relationships WHERE eligible = 1
            ORDER BY active_weeks LIMIT 2 - (SELECT count(*) FROM relationships
                                             WHERE eligible = 1) % 2
            OFFSET (SELECT (count(*) - 1) / 2 FROM relationships WHERE eligible = 1))"""),
    }


def format_report(report: dict) -> str:
    lines = [
        f"corpus                     {report['corpus_weeks']:>6,} weeks",
        f"relationships              {report['relationships']:>6,}   (person x direct/group)",
        f"with a shape to read       {report['eligible']:>6,}"
        f"   ({report['eligible_direct']:,} direct, {report['eligible_group']:,} group)",
        f"median active weeks        {report['median_active']:>6.0f}"
        f"   of {report['corpus_weeks']:,}",
        f"weekly rows written        {report['weeks_written']:>6,}   (zero-filled)",
    ]
    if report["direction_unusable"]:
        lines.append(f"direction unusable         {report['direction_unusable']:>6,}"
                     "   (M2 found your side of these lost — volume only)")
    lines.append("excluded:")
    for reason, n in sorted(report["excluded"].items(), key=lambda kv: -kv[1]):
        lines.append(f"  {reason:<24} {n:>6,}")
    return "\n".join(lines)
