# Asks the owner which place a name means. Shows message text: for their own terminal.

import sqlite3
import sys
from datetime import datetime

from conscience.graph import choices
from conscience.graph.locate import AMBIGUOUS

SHOWN = 8          # places offered at once; m shows as many again
SNIPPETS = 3       # messages shown for each name
WIDTH = 90         # characters of each

INTRO = """\
Each name below could be more than one place. The likeliest is first.
Type its number, m for more places where there are any, n if it is none of them, Enter to decide
later, or q to stop.
Each answer is saved as you give it."""


def _snippets(conn: sqlite3.Connection, name: str) -> list[str]:
    # The first, middle and last messages naming it, cut to the words around the name.
    from conscience.graph.build import sample

    ids = [i for (i,) in conn.execute(
        "SELECT m.id FROM place_mentions pm JOIN messages m ON m.id = pm.message_id"
        " WHERE pm.name = ? ORDER BY m.ts_unix, m.id", (name,))]
    out = []
    for message in sample(ids, SNIPPETS):
        ts, text = conn.execute("SELECT ts_unix, text FROM messages WHERE id = ?",
                                (message,)).fetchone()
        text = " ".join(text.split())
        start = max(0, text.casefold().find(name) - WIDTH // 2)
        cut = text[start:start + WIDTH]
        out.append(f"{datetime.fromtimestamp(ts):%Y-%m-%d}  {'…' if start else ''}{cut}"
                   f"{'…' if start + WIDTH < len(text) else ''}")
    return out


def _options(conn: sqlite3.Connection, name: str) -> list[tuple]:
    return conn.execute("SELECT geonameid, described, kind, population FROM place_options"
                        " WHERE place = ? ORDER BY rank", (name,)).fetchall()


def _show(options: list[tuple], start: int, out) -> int:
    # The next few, numbered on from the last. Returns how many have been shown.
    end = min(start + SHOWN, len(options))
    for n, (_, described, kind, population) in enumerate(options[start:end], start + 1):
        people = f", {population:,} people" if population else ""
        print(f"  {n}. {described} ({kind}{people})", file=out)
    if end < len(options):
        print(f"  m. show more ({len(options) - end} left)", file=out)
    return end


def _ask(conn: sqlite3.Connection, name: str, read, out) -> str:
    # "saved", "later" or "stop".
    options = _options(conn, name)
    print(f"\n— {name} —", file=out)
    for line in _snippets(conn, name):
        print(f"  {line}", file=out)
    print(file=out)
    shown = _show(options, 0, out)
    while True:
        more = shown < len(options)
        try:
            answer = read(f"\n  Which one? [1-{shown}/{'m/' * more}n/Enter/q] ").strip().lower()
        except EOFError:
            return "stop"
        if answer in ("", "q"):
            return "later" if not answer else "stop"
        if answer == "n":
            choices.save(name, None)
            return "saved"
        if answer == "m" and more:
            shown = _show(options, shown, out)
            continue
        # Only a number that has been on the screen, so nothing is chosen unseen.
        if answer.isascii() and answer.isdigit() and 1 <= int(answer) <= shown:
            choices.save(name, options[int(answer) - 1][0])
            return "saved"
        print(f"  Type a number from 1 to {shown}, {'m, ' * more}n, Enter or q.", file=out)


def session(conn: sqlite3.Connection, *, read=None, out=None) -> int:
    # Every name still ambiguous, most mentioned first. Returns how many were decided.
    out, read = out or sys.stdout, read or input
    names = [name for (name,) in conn.execute(
        "SELECT c.place FROM place_coords c JOIN place_candidates p ON p.name = c.place"
        " WHERE c.status = ? ORDER BY p.mentions DESC, c.place", (AMBIGUOUS,))]
    if not names:
        print("No place names are waiting for you to decide.", file=out)
        return 0
    choices.load()                       # a file that can't be read stops here, before any question
    print(INTRO, file=out)
    decided = 0
    for name in names:
        did = _ask(conn, name, read, out)
        if did == "stop":
            break
        decided += did == "saved"
    print(f"\n{decided:,} decided, {len(names) - decided:,} left.", file=out)
    return decided


def change(conn: sqlite3.Connection, name: str, *, read=None, out=None) -> int:
    # One name again, whatever was decided. Returns how many were decided: 1 or 0.
    from conscience.graph.ner import normalize

    out, read = out or sys.stdout, read or input
    name = normalize(name)
    if not _options(conn, name):
        known = conn.execute("SELECT 1 FROM place_coords WHERE place = ?", (name,)).fetchone()
        print("The place list has nothing by that name." if known else
              "That isn't one of your places: `conscience places` lists them.", file=out)
        return 0
    choices.load()
    return int(_ask(conn, name, read, out) == "saved")
