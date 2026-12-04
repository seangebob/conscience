"""M4.2: run the detector over every eligible relationship and keep the answer.

Every changepoint is written with its date and the two messages that bracket
it — the last one before the change and the first one after. That is the
milestone's bar, and it is what lets anyone check a detected shift against the
conversation instead of taking a curve's word for it. `first_after` is NULL
only when nothing has been said since: a relationship that stopped has no
"after" message, and inventing one would be the worst kind of evidence.

The current week is left out. The snapshot is taken part-way through it, so its
count is a fraction of a week's, and a relationship would appear to drop off at
exactly the moment it was measured.
"""

import sqlite3
from collections import Counter
from datetime import datetime, timezone

import numpy as np

from conscience.db import sql_values
from conscience.retrieve import drop_selections
from conscience.signal.changepoints import shape_of

SHAPES = ("steady", "faded", "new", "reawakened", "seasonal")
CHANGES = ("start", "stop")
# Shapes that make a claim about who stopped talking to whom. None of the five
# above do — they are read from volume alone — so this is empty. It exists so
# that adding one ("one-sided", say) is guarded from the first commit: M4.3's
# invariant refuses any of these where M2 lost your side of the conversation.
DIRECTION_DEPENDENT: tuple[str, ...] = ()

SCHEMA = [
    f"""CREATE TABLE shapes (
        person_id       INTEGER NOT NULL,
        chat_kind       TEXT NOT NULL,
        shape           TEXT NOT NULL CHECK (shape IN {sql_values(SHAPES)}),
        why             TEXT NOT NULL,         -- one line a person can check
        pattern         TEXT NOT NULL,         -- the on/off sequence, e.g. on-off-on
        weeks_analysed  INTEGER NOT NULL,      -- the unfinished current week excluded
        -- Carried from `relationships`: NULL for a group, 0 where M2 lost
        -- your side. None of these shapes depends on direction, but a
        -- narrator reading one must not turn it into "you stopped replying".
        direction_known INTEGER CHECK (direction_known IN (0, 1)),
        PRIMARY KEY (person_id, chat_kind),
        FOREIGN KEY (person_id, chat_kind) REFERENCES relationships (person_id, chat_kind)
    )""",
    f"""CREATE TABLE changepoints (
        person_id     INTEGER NOT NULL,
        chat_kind     TEXT NOT NULL,
        week          INTEGER NOT NULL,        -- the first week of the new regime
        week_start    INTEGER NOT NULL,        -- Monday 00:00 UTC, unix time
        kind          TEXT NOT NULL CHECK (kind IN {sql_values(CHANGES)}),
        rate_before   REAL NOT NULL,           -- messages per week
        rate_after    REAL NOT NULL,
        active_before REAL NOT NULL,           -- share of weeks with any message
        active_after  REAL NOT NULL,
        last_before   INTEGER REFERENCES messages(id),   -- NULL: nothing earlier
        first_after   INTEGER REFERENCES messages(id),   -- NULL: nothing since
        PRIMARY KEY (person_id, chat_kind, week),
        FOREIGN KEY (person_id, chat_kind) REFERENCES relationships (person_id, chat_kind),
        CHECK (last_before IS NOT NULL OR first_after IS NOT NULL)
    )""",
]


def _month(week_start: int) -> str:
    """How a person names a time: "Mar 2025", not "week 59 of 152"."""
    return datetime.fromtimestamp(week_start, timezone.utc).strftime("%b %Y")


def _drop(conn: sqlite3.Connection) -> None:
    drop_selections(conn)   # anchored to these changepoints
    conn.execute("DROP TABLE IF EXISTS changepoints")
    conn.execute("DROP TABLE IF EXISTS shapes")


def _bracket(conn, person_id: int, kind: str, boundary: int) -> tuple[int | None, int | None]:
    """The last message before `boundary` and the first at or after it."""
    before = conn.execute(
        "SELECT message_id FROM person_messages WHERE person_id = ? AND chat_kind = ?"
        " AND ts_unix < ? ORDER BY ts_unix DESC, message_id DESC LIMIT 1",
        (person_id, kind, boundary)).fetchone()
    after = conn.execute(
        "SELECT message_id FROM person_messages WHERE person_id = ? AND chat_kind = ?"
        " AND ts_unix >= ? ORDER BY ts_unix, message_id LIMIT 1",
        (person_id, kind, boundary)).fetchone()
    return (before[0] if before else None), (after[0] if after else None)


def build_shapes(conn: sqlite3.Connection, *, manage_transaction: bool = True) -> dict:
    """Detect, classify and store. Requires M4.1's series."""
    counts: Counter = Counter()
    if manage_transaction:
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
    try:
        _drop(conn)
        for stmt in SCHEMA:
            conn.execute(stmt)
        series: dict[tuple[int, str], list[tuple[int, int]]] = {}
        for person_id, kind, week_start, n in conn.execute(
            "SELECT w.person_id, w.chat_kind, w.week_start, w.messages FROM relationship_weeks w"
            " ORDER BY w.person_id, w.chat_kind, w.week"
        ):
            series.setdefault((person_id, kind), []).append((week_start, n))
        direction = {(p, k): d for p, k, d in conn.execute(
            "SELECT person_id, chat_kind, direction_known FROM relationships WHERE eligible = 1")}

        for (person_id, kind), weeks in series.items():
            weeks = weeks[:-1]   # the current week is unfinished
            x = np.array([n for _, n in weeks])
            shape, why, segs = shape_of(x, label=lambda w, weeks=weeks: _month(weeks[w][0]))
            pattern = "-".join("on" if s.on else "off" for s in segs)
            counts[shape] += 1
            conn.execute(
                "INSERT INTO shapes (person_id, chat_kind, shape, why, pattern, weeks_analysed,"
                " direction_known) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (person_id, kind, shape, why, pattern, len(x), direction.get((person_id, kind))))
            for prev, seg in zip(segs, segs[1:]):
                start = weeks[seg.start][0]
                last_before, first_after = _bracket(conn, person_id, kind, start)
                conn.execute(
                    "INSERT INTO changepoints (person_id, chat_kind, week, week_start, kind,"
                    " rate_before, rate_after, active_before, active_after,"
                    " last_before, first_after) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (person_id, kind, seg.start, start, "start" if seg.on else "stop",
                     prev.rate, seg.rate, prev.active_rate, seg.active_rate,
                     last_before, first_after))
                counts["changepoints"] += 1
        report = _report(conn, counts, len(series))
        if manage_transaction:
            conn.execute("COMMIT")
    except BaseException:
        if manage_transaction:
            conn.execute("ROLLBACK")
        raise
    return report


def _report(conn, counts: Counter, relationships: int) -> dict:
    q = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "relationships": relationships,
        "shapes": {s: counts[s] for s in SHAPES},
        "changepoints": counts["changepoints"],
        "unbracketed": q("SELECT count(*) FROM changepoints"
                         " WHERE last_before IS NULL AND first_after IS NULL"),
        "silent_since": q("SELECT count(*) FROM changepoints WHERE first_after IS NULL"),
        "shaped_without_direction": q(
            "SELECT count(*) FROM shapes WHERE direction_known = 0"),
    }


def format_report(report: dict) -> str:
    lines = [f"relationships read         {report['relationships']:>6,}",
             f"changepoints               {report['changepoints']:>6,}"
             f"   (each dated, with the messages either side)"]
    for shape in SHAPES:
        lines.append(f"  {shape:<24} {report['shapes'][shape]:>6,}")
    if report["silent_since"]:
        lines.append(f"stopped, nothing since      {report['silent_since']:>5,}"
                     "   (no message after the change to bracket it with)")
    if report["shaped_without_direction"]:
        lines.append(f"direction unknown          {report['shaped_without_direction']:>6,}"
                     "   (shape is from volume; M2 lost your side of it)")
    return "\n".join(lines)
