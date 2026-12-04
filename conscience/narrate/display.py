"""Owner-facing view of M6: what the model wrote about one person, and why.

For the owner's own terminal only — it prints names, messages, and what a
model wrote about them.

Each kept sentence is shown with the messages it cites directly underneath,
so the claim and its evidence can be read side by side. What the model wrote
and was not allowed to keep comes after, with the reason — the uncited lines
are as much the result as the kept ones.
"""

import json
import sqlite3
import sys

from conscience.signal.display import _who, find_person, local_time, snippet

WHY = {"uncited": "no citation", "unknown_citation": "cited a number it was not shown",
       "malformed": "not one cited statement", "preamble": "a heading"}


def show_person(conn: sqlite3.Connection, query: str, out=None) -> int:
    out = out or sys.stdout
    pid, found = find_person(conn, query, out)
    if pid is None:
        return found
    print(_who(conn, pid), file=out)
    narrations = conn.execute(
        "SELECT chat_kind, model, prompt_version, shown, attempts, chosen, accepted"
        " FROM narrations WHERE person_id = ? ORDER BY chat_kind", (pid,)).fetchall()
    if not narrations:
        print("\n  Not narrated. Only relationships with a shape are (50+ messages over 12+"
              " active weeks); if this one has one, run `conscience narrate`.", file=out)
    for kind, model, version, shown, attempts, chosen, accepted in narrations:
        tries = f", on attempt {chosen + 1} of {attempts}" if attempts > 1 else ""
        print(f"\n  {kind} — {accepted} sentence(s) kept, from {shown} messages shown"
              f"  ({model}, prompt {version}{tries})", file=out)
        number = {m: n for n, m in conn.execute(
            "SELECT number, message_id FROM narration_messages WHERE person_id = ?"
            " AND chat_kind = ?", (pid, kind))}
        for text, cited in conn.execute(
                "SELECT text, cited_message_ids FROM claims WHERE person_id = ? AND chat_kind = ?"
                " ORDER BY position", (pid, kind)):
            print(f"\n  {text}", file=out)
            for message_id in json.loads(cited):
                ts, body, mine, author = conn.execute(
                    "SELECT m.ts_unix, m.text, m.is_from_me, pm.person_id FROM messages m"
                    " LEFT JOIN person_messages pm ON pm.message_id = m.id WHERE m.id = ?",
                    (message_id,)).fetchone()
                who = "you" if mine else ("them" if kind == "direct" or author == pid
                                          else _who(conn, author) if author else "someone")
                print(f"      [{number[message_id]}] {local_time(ts)}  {who}: {snippet(body, 120)}",
                      file=out)
        dropped = conn.execute(
            "SELECT attempt, text, reason FROM claim_rejections WHERE person_id = ?"
            " AND chat_kind = ? AND reason != 'preamble' ORDER BY attempt, line_number",
            (pid, kind)).fetchall()
        if dropped:
            print("\n  Written, and not kept:", file=out)
            for attempt, text, reason in dropped:
                where = f"attempt {attempt + 1}, " if attempts > 1 else ""
                print(f"      ({where}{WHY.get(reason, reason)}) {snippet(text, 120)}", file=out)
    print("\nEach kept sentence is shown with the messages it cites. Whether those messages"
          " actually support it is M7's question: citing is not the same as being right.",
          file=out)
    return 1
