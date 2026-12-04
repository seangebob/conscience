"""Read one person's messages, filtered. A template: fill in the block below,
or pass the same settings as options, then run it in your own terminal:

    uv run python scripts/messages.py
    uv run python scripts/messages.py --person ada --from 2025-03-01 --to 2025-03-31 --grep dinner

Shows message text, so it is for you to read, not to paste anywhere. It reads
memory.db read-only, so it reflects the last snapshot, not the live Messages app.

Direct chats show both sides. Group chats show only what they wrote: a group
message you sent was addressed to the room, not to them.
"""

# ---- Fill these in (an option on the command line overrides each one) -------
PERSON = ""        # part of their name, or of their phone number / email
FROM = ""          # first day to show, "YYYY-MM-DD"; empty = from the start
TO = ""            # last day to show (included), "YYYY-MM-DD"; empty = to the end
GREP = ""          # only messages containing this text, any case; empty = all
CHAT = "all"       # "direct", "group" or "all"
WHO = "both"       # "them", "me" or "both"
LIMIT = 0          # show at most this many; 0 = no limit
NEWEST = False     # with LIMIT: the most recent N instead of the first N
# -----------------------------------------------------------------------------

import argparse
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from conscience import netguard  # noqa: E402
from conscience.db import MEMORY_DB  # noqa: E402
from conscience.signal.display import find_person  # noqa: E402


def day(value: str) -> datetime:
    try:
        return datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a date like 2025-03-01") from None


def parse(argv):
    p = argparse.ArgumentParser(description="One person's messages, filtered (shows text).")
    p.add_argument("--person", default=PERSON, help="part of a name, phone number or email")
    p.add_argument("--from", dest="start", type=day, default=day(FROM) if FROM else None,
                   help="first day, YYYY-MM-DD")
    p.add_argument("--to", dest="end", type=day, default=day(TO) if TO else None,
                   help="last day (included), YYYY-MM-DD")
    p.add_argument("--grep", default=GREP, help="only messages containing this, any case")
    p.add_argument("--chat", choices=["direct", "group", "all"], default=CHAT)
    p.add_argument("--who", choices=["them", "me", "both"], default=WHO)
    p.add_argument("--limit", type=int, default=LIMIT, help="at most this many; 0 = all")
    p.add_argument("--newest", action="store_true", default=NEWEST,
                   help="with --limit, the most recent ones")
    args = p.parse_args(argv)
    if not args.person:
        p.error("say whose messages: set PERSON at the top of this file, or pass --person")
    return args


def open_readonly(path: Path) -> sqlite3.Connection | None:
    if not path.exists():
        return None
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)


def main(argv=None, db: Path = MEMORY_DB, out=None) -> int:
    out = out or sys.stdout
    args = parse(argv)
    conn = open_readonly(Path(db))
    has_people = conn and conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name = 'person_messages'").fetchone()
    if not has_people:
        print("No people in memory.db yet: run `conscience ingest` and `conscience resolve` first.",
              file=out)
        return 1

    pid, _ = find_person(conn, args.person, out)
    if pid is None:
        return 1

    sql = ("SELECT m.id, m.ts_unix, m.chat_kind, m.is_from_me, c.name, m.text"
           " FROM person_messages pm JOIN messages m ON m.id = pm.message_id"
           " LEFT JOIN chats c ON c.id = m.chat_id"
           " WHERE pm.person_id = ? AND m.text IS NOT NULL")
    params: list = [pid]
    if args.start:
        sql += " AND m.ts_unix >= ?"
        params.append(int(args.start.timestamp()))
    if args.end:
        sql += " AND m.ts_unix < ?"
        params.append(int((args.end + timedelta(days=1)).timestamp()))
    if args.chat != "all":
        sql += " AND m.chat_kind = ?"
        params.append(args.chat)
    if args.who != "both":
        sql += " AND m.is_from_me = ?"
        params.append(1 if args.who == "me" else 0)
    rows = conn.execute(sql + " ORDER BY m.ts_unix, m.id", params).fetchall()

    # Matched in Python, like the name: SQL LIKE folds only ASCII case.
    if args.grep:
        wanted = args.grep.casefold()
        rows = [r for r in rows if wanted in r[5].casefold()]
    total = len(rows)
    if args.limit > 0:
        rows = rows[-args.limit:] if args.newest else rows[:args.limit]

    for mid, ts, kind, from_me, chat_name, text in rows:
        when = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
        where = "direct" if kind == "direct" else (chat_name or "group")
        print(f"#{mid:<6} {when}  [{where}]  {'me' if from_me else 'them'}: "
              f"{' '.join(text.split())}", file=out)
    shown = f"{len(rows)} of {total}" if len(rows) < total else f"{total}"
    print(f"\n{shown} message{'s' if total != 1 else ''}.", file=out)
    return 0


if __name__ == "__main__":
    netguard.install()  # offline, like every conscience command
    sys.exit(main())
