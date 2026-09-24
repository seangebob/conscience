"""Owner-facing views of M4. Everything here prints names, and `person` prints
message text — for the owner's own terminal only.

The sparkline draws the signal the detector reads: the share of weeks in each
stretch that had any message at all, with an empty stretch drawn as a blank.
Drawing message counts instead would show a picture the detector never saw,
and the owner would be judging the wrong thing.
"""

import sqlite3
import sys
from datetime import datetime, timezone

BLOCKS = " ▁▂▃▄▅▆▇█"
COLUMNS = 38


def sparkline(weekly: list[int], columns: int = COLUMNS) -> str:
    """One character per stretch of weeks; height is how many of them were active."""
    n = len(weekly)
    if n == 0:
        return ""
    columns = min(columns, n)
    out = []
    for c in range(columns):
        chunk = weekly[c * n // columns:(c + 1) * n // columns]
        share = sum(1 for v in chunk if v > 0) / len(chunk)
        out.append(" " if share == 0 else BLOCKS[max(1, round(share * 8))])
    return "".join(out)


def markers(weeks: list[int], n: int, columns: int = COLUMNS) -> str:
    """A caret under the stretch where each changepoint falls."""
    columns = min(columns, n) if n else columns
    line = [" "] * columns
    for w in weeks:
        line[min(columns - 1, w * columns // n)] = "^"
    return "".join(line).rstrip()


def week_label(week_start: int) -> str:
    """The Monday a week begins on, as a calendar date rather than a moment."""
    return datetime.fromtimestamp(week_start, timezone.utc).strftime("%Y-%m-%d")


def local_time(ts: int) -> str:
    return datetime.fromtimestamp(ts).astimezone().strftime("%Y-%m-%d %H:%M")


def snippet(text: str | None, width: int = 70) -> str:
    if not text:
        # Reactions never reach here — M1 skips them — so a text-less message
        # is an attachment, sticker or sketch.
        return "(no text: an attachment, sticker or sketch)"
    flat = " ".join(text.split())
    return f'"{flat[:width - 1]}…"' if len(flat) > width else f'"{flat}"'


def _who(conn, person_id: int) -> str:
    name, key = conn.execute(
        "SELECT p.name, (SELECT min(key) FROM person_handles WHERE person_id = p.id)"
        " FROM persons p WHERE p.id = ?", (person_id,)).fetchone()
    return name or key


def _weekly(conn, person_id: int, kind: str, limit: int) -> list[int]:
    return [r[0] for r in conn.execute(
        "SELECT messages FROM relationship_weeks WHERE person_id = ? AND chat_kind = ?"
        " AND week < ? ORDER BY week", (person_id, kind, limit))]


def _span(conn) -> tuple[str, str]:
    lo, hi = conn.execute("SELECT min(week_start), max(week_start) FROM relationship_weeks"
                          ).fetchone()
    fmt = lambda ts: datetime.fromtimestamp(ts, timezone.utc).strftime("%b %Y")  # noqa: E731
    return fmt(lo), fmt(hi)


def show_list(conn: sqlite3.Connection, n: int, out=None) -> int:
    """Every shaped relationship, busiest first, numbered for the owner to judge."""
    out = out or sys.stdout
    rows = conn.execute(
        "SELECT s.person_id, s.chat_kind, s.shape, s.why, s.weeks_analysed, r.messages"
        " FROM shapes s JOIN relationships r USING (person_id, chat_kind)"
        " ORDER BY r.messages DESC LIMIT ?", (n,)).fetchall()
    if not rows:
        from memgraph.signal.frequency import MIN_ACTIVE_WEEKS, MIN_MESSAGES
        print(f"No relationship has a shape yet: it takes {MIN_MESSAGES}+ messages spread over"
              f" {MIN_ACTIVE_WEEKS}+ active weeks, and none here has both.", file=out)
        return 0
    first, last = _span(conn)
    people = len({pid for pid, *_ in rows})
    plural = lambda n, one, many: f"{n} {one if n == 1 else many}"  # noqa: E731
    print(f"{plural(len(rows), 'relationship', 'relationships')} across"
          f" {plural(people, 'person', 'people')}, busiest first.", file=out)
    if people < len(rows):
        twice = len(rows) - people
        print(f"  {plural(twice, 'person appears', 'people appear')} twice: once one-on-one,"
              " once in group chats."
              " The two are kept apart\n  on purpose — a busy group is not a close friendship.",
              file=out)
    print(f"  Sparklines run {first} → {last}; height is the share of weeks with any message,"
          " a blank is silence.\n", file=out)
    print(f"{'#':>3}  {'who':<24} {'':6} {'msgs':>6}  {'shape':<11} {'':{COLUMNS}}", file=out)
    for i, (pid, kind, shape, why, weeks, msgs) in enumerate(rows, 1):
        bar = sparkline(_weekly(conn, pid, kind, weeks))
        print(f"{i:>3}  {_who(conn, pid)[:24]:<24} {kind:6} {msgs:>6,}  {shape:<11} {bar}",
              file=out)
        print(f"{'':>3}  {'':<24} {'':6} {'':>6}  {'':<11} {why.rsplit(' (', 1)[0]}", file=out)
    print("\nThe test for M4 is the shape word, not the sparkline: of the first 20 lines, does"
          " faded / new /\nsteady / reawakened / seasonal match what you remember for at least 15?"
          " Tell me the numbers that\nare wrong. Detail on any one: `memgraph shape --person NAME`.",
          file=out)
    return len(rows)


def show_person(conn: sqlite3.Connection, query: str, out=None) -> int:
    """One person's relationships, with every change dated and bracketed."""
    out = out or sys.stdout
    # Matched in Python, not with SQL LIKE: SQLite's lower() only folds ASCII,
    # so "Élise" could never be found by typing "élise" — and LIKE would read
    # an underscore in the query as "any character".
    wanted = query.casefold()
    matches = [pid for pid, name, keys in conn.execute(
        "SELECT p.id, p.name, group_concat(ph.key, char(31)) FROM persons p"
        " JOIN person_handles ph ON ph.person_id = p.id"
        " WHERE p.kind = 'person' AND p.is_self = 0 GROUP BY p.id ORDER BY p.id")
        if wanted in (name or "").casefold()
        or any(wanted in key.casefold() for key in keys.split("\x1f"))]
    if not matches:
        print(f"No one matches {query!r}.", file=out)
        return 0
    if len(matches) > 1:
        print(f"{len(matches)} people match {query!r} — be more specific:", file=out)
        for pid in matches[:12]:
            print(f"  {_who(conn, pid)}", file=out)
        return len(matches)
    pid = matches[0]
    print(_who(conn, pid), file=out)
    relationships = conn.execute(
        "SELECT chat_kind, messages, eligible, excluded_for, active_weeks FROM relationships"
        " WHERE person_id = ? ORDER BY chat_kind", (pid,)).fetchall()
    if not relationships:
        print("\n  No messages with them in this history — they are in your contacts,"
              " not in your conversations.", file=out)
    for kind, messages, eligible, excluded, active in relationships:
        print(f"\n  {kind}: {messages:,} messages over {active} active weeks", file=out)
        if not eligible:
            print(f"  no shape — {excluded.replace('_', ' ')}", file=out)
            continue
        shape, why, weeks, direction = conn.execute(
            "SELECT shape, why, weeks_analysed, direction_known FROM shapes"
            " WHERE person_id = ? AND chat_kind = ?", (pid, kind)).fetchone()
        changes = conn.execute(
            "SELECT week, week_start, kind, rate_before, rate_after, active_before, active_after,"
            " last_before, first_after FROM changepoints WHERE person_id = ? AND chat_kind = ?"
            " ORDER BY week", (pid, kind)).fetchall()
        weekly = _weekly(conn, pid, kind, weeks)
        print(f"  {shape.upper()}: {why}", file=out)
        print(f"  {sparkline(weekly)}", file=out)
        if changes:
            print(f"  {markers([c[0] for c in changes], len(weekly))}", file=out)
        if direction == 0:
            print("  (your side of this conversation was partly lost in the source: the shape"
                  " is from volume, and says nothing about who went quiet)", file=out)
        for week, start, change, rb, ra, ab, aa, before, after in changes:
            print(f"\n  week of {week_label(start)}  {change:<5}  {rb:.1f} → {ra:.1f}"
                  f" messages/week  ({ab:.0%} → {aa:.0%} of weeks active)", file=out)
            for label, mid in (("last before", before), ("first after", after)):
                if mid is None:
                    print(f"      {label}  (nothing{' since' if label == 'first after' else ''})",
                          file=out)
                    continue
                ts, text, mine = conn.execute(
                    "SELECT ts_unix, text, is_from_me FROM messages WHERE id = ?",
                    (mid,)).fetchone()
                print(f"      {label}  {local_time(ts)}  {'you' if mine else 'them'}: "
                      f"{snippet(text)}", file=out)
    return 1
