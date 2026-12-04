"""Owner-facing view of M5: the windows picked for one person, with their text.

For the owner's own terminal only — it prints names and messages.

M5's last test is whether these are the windows you would have picked
yourself, so each is shown whole, with the moment it was picked to stand for
and when it happened. Judged as a set: not every window a favourite, but
together the way it started, when it was busiest, what happened around each
change, and where it stands.
"""

import json
import sqlite3
import sys
from datetime import datetime, timezone

from conscience.signal.display import _who, find_person, local_time, snippet

MOMENTS = {
    "earliest": "among the first on record",
    "busiest": "from the busiest stretch",
    "latest": "among the most recent",
    "place": "a place comes up",
    "elsewhere": "from the rest, once those ran out",
}


def _month(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%b %Y")


def describe(anchor: str, changes: dict[int, tuple[str, int]]) -> str:
    """What an anchor means, in words: "last before it went quiet, Mar 2025"."""
    if not anchor.startswith("change:"):
        return MOMENTS.get(anchor, anchor)
    _, week, side = anchor.split(":")
    kind, week_start = changes[int(week)]
    event = "it went quiet" if kind == "stop" else "it picked up"
    return f"{'last before' if side == 'before' else 'first after'} {event}, {_month(week_start)}"


def show_person(conn: sqlite3.Connection, query: str, out=None) -> int:
    """Every window picked for one person, oldest first, each with why."""
    out = out or sys.stdout
    pid, found = find_person(conn, query, out)
    if pid is None:
        return found
    print(_who(conn, pid), file=out)
    relationships = conn.execute(
        "SELECT r.chat_kind, r.eligible, r.excluded_for, s.shape FROM relationships r"
        " LEFT JOIN shapes s USING (person_id, chat_kind)"
        " WHERE r.person_id = ? ORDER BY r.chat_kind", (pid,)).fetchall()
    if not relationships:
        print("\n  No messages with them in this history.", file=out)
    for kind, eligible, excluded, shape in relationships:
        if not eligible:
            print(f"\n  {kind}: nothing picked — no shape ({excluded.replace('_', ' ')}),"
                  " and M5 only picks for relationships with one", file=out)
            continue
        picks = conn.execute(
            "SELECT s.window_id, s.anchors, w.first_ts, w.last_ts, w.chat_id FROM selections s"
            " JOIN windows w ON w.id = s.window_id"
            " WHERE s.person_id = ? AND s.chat_kind = ? ORDER BY s.rank", (pid, kind)).fetchall()
        changes = {week: (change, start) for week, change, start in conn.execute(
            "SELECT week, kind, week_start FROM changepoints WHERE person_id = ?"
            " AND chat_kind = ?", (pid, kind))}
        print(f"\n  {kind} — {shape}: {len(picks)} windows picked", file=out)
        # Oldest first: read as a story, not in the order they were chosen.
        for n, (window_id, anchors, first_ts, last_ts, chat_id) in enumerate(
                sorted(picks, key=lambda p: p[2]), 1):
            why = "; ".join(describe(a, changes) for a in json.loads(anchors))
            where = ""
            if kind == "group":
                name, = conn.execute("SELECT name FROM chats WHERE id = ?", (chat_id,)).fetchone()
                where = f"  in “{name}”" if name else "  in an unnamed group"
            print(f"\n  {n}. {local_time(first_ts)}{where}  — {why}", file=out)
            for ts, text, mine, sender in conn.execute(
                "SELECT m.ts_unix, m.text, m.is_from_me, pm.person_id FROM window_messages wm"
                " JOIN messages m ON m.id = wm.message_id"
                " LEFT JOIN person_messages pm ON pm.message_id = m.id"
                " WHERE wm.window_id = ? ORDER BY wm.position", (window_id,)):
                # In a room, "them" would not say which of them: name everyone.
                who = "you" if mine else ("them" if kind == "direct"
                                          else _who(conn, sender) if sender else "someone")
                clock = datetime.fromtimestamp(ts).astimezone().strftime("%H:%M")
                print(f"       {clock}  {who}: {snippet(text, 160)}", file=out)
    print("\nThe test for M5: are these the windows you would have picked yourself?"
          " Judge them as a set — how it started, when it was busiest, what happened"
          " around each change, where it stands — not each one as a favourite.", file=out)
    return 1
