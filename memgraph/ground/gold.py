"""M7.3: the owner's own labels — the only ground truth M7 has.

A verifier nobody checked turns an unknown into a false claim of rigour. So
before M7 reports any rate, the owner labels sentences by hand, and M7.4 fits
the verifier to half of those labels and measures it on the other half.

The question is the verifier's question, asked of a person: *do these
messages show that this sentence is true?* Not whether it is true — the owner
knows things no message says, and a sentence that happens to be right about
something its sources never mention is still a sentence the narrator made up.

Labelling is blind: the session shows the sentence and its cited messages,
exactly as the narrator and the judge saw them, and nothing the verifier
thought. Seeing a verdict first would pull the label toward it, and the
agreement measured afterwards would partly be the verifier agreeing with
itself.

Labels are the owner's work, so they are kept across every rebuild and never
pruned: each is filed under the claim's stable key (the sentence and the
source's own ids for what it cites), and a sentence narrated again, word for
word from the same messages, finds its label waiting. A label stores the key,
one word, and when — no text.
"""

import hashlib
import sqlite3
import sys
from datetime import datetime, timezone

from memgraph.ground.evidence import Claim, claims as load_claims

LABELS = ("supported", "unsupported")
TARGET = 100          # the milestone asks for 50–100; M7.4 needs 50 to calibrate at all
MINIMUM = 50

GOLD_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS gold_labels (
        claim_key   TEXT PRIMARY KEY,
        label       TEXT NOT NULL CHECK (label IN ('supported', 'unsupported')),
        labelled_at TEXT NOT NULL
    )""",
]
PERSISTENT = ("gold_labels",)

INTRO = """\
For each sentence below, answer one question: do the messages under it show
that the sentence is true? Go only by those messages — not by what you
remember. A sentence that is right about your life but not shown by these
messages is a "no".

  y  yes, the messages show it      n  no, they do not
  s  skip this one                   u  undo the last label
  q  stop (every label so far is saved)
"""


def ensure(conn: sqlite3.Connection) -> None:
    for stmt in GOLD_SCHEMA:
        conn.execute(stmt)


def labels(conn: sqlite3.Connection) -> dict[str, str]:
    ensure(conn)
    return dict(conn.execute("SELECT claim_key, label FROM gold_labels"))


def order(found: list[Claim]) -> list[Claim]:
    """A fixed shuffle: spread across relationships, the same on every session."""
    return sorted(found, key=lambda c: hashlib.sha256(c.key.encode()).hexdigest())


def counts(conn: sqlite3.Connection) -> dict:
    """How many of the current sentences carry a label, and of which kind. Counts only."""
    have = labels(conn)
    keys = {c.key for c in load_claims(conn)}
    current = [label for key, label in have.items() if key in keys]
    return {"labelled": len(current), "supported": current.count("supported"),
            "unsupported": current.count("unsupported"),
            "waiting": len(have) - len(current)}     # for sentences not narrated just now


def session(conn: sqlite3.Connection, *, read=None, out=None, limit: int | None = None) -> int:
    """Ask the owner about unlabelled sentences until they stop. Shows text:
    for the owner's own terminal. Returns how many labels were added."""
    out = out or sys.stdout
    read = read or input                 # looked up now, not when this was defined
    conn.isolation_level = None          # every label commits as it is given
    ensure(conn)
    found = load_claims(conn)
    have = labels(conn)
    # One label per key: the same sentence citing the same messages in two
    # narrations (direct and group, say) is one question, asked once.
    todo = list({c.key: c for c in reversed(order(found)) if c.key not in have}.values())[::-1]
    done = sum(c.key in have for c in found)
    if not found:
        print("No sentences to label: `memgraph narrate` has kept none yet.", file=out)
        return 0
    if not todo:
        print(f"Every one of the {len(found):,} sentences is labelled.", file=out)
        return 0
    print(INTRO, file=out)
    added: list[tuple[str, int]] = []      # (key, where in `todo`), newest last, for undo
    i = 0
    while i < len(todo) and (limit is None or len(added) < limit):
        claim = todo[i]
        print(f"\n— {done + len(added) + 1} of {min(TARGET, len(found))} —", file=out)
        print(f"\n  {claim.text}\n", file=out)
        for c in claim.cited:
            print(f"    [{c.number}] {c.speaker}: {c.text}", file=out)
        try:
            answer = read("\n  Do these messages show it? [y/n/s/u/q] ").strip().lower()
        except EOFError:
            break
        if answer == "q":
            break
        if answer == "u":
            if added:
                key, i = added.pop()       # back to it; anything skipped since comes round again
                conn.execute("DELETE FROM gold_labels WHERE claim_key = ?", (key,))
                print("  (last label undone)", file=out)
            else:
                print("  (nothing to undo this session)", file=out)
            continue
        if answer in ("y", "n"):
            conn.execute(
                "INSERT INTO gold_labels (claim_key, label, labelled_at) VALUES (?, ?, ?)",
                (claim.key, "supported" if answer == "y" else "unsupported",
                 datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
            added.append((claim.key, i))
        elif answer != "s":
            print("  Type y, n, s, u or q.", file=out)
            continue
        i += 1
    total = done + len(added)
    print(f"\n{len(added):,} labelled now; {total:,} of {len(found):,} sentences labelled in all.",
          file=out)
    if total < MINIMUM:
        print(f"M7 needs {MINIMUM} before it can calibrate; {TARGET} is the aim.", file=out)
    return len(added)


REVIEW_INTRO = """\
Your labels, one at a time, with the messages each sentence cites. The
question is the same as before: do these messages show the sentence is true?

  Enter or k  keep it as it is       y / n  change it to yes / no
  d  delete it (it comes back unlabelled)  q  stop (every change so far is saved)
"""


def review(conn: sqlite3.Connection, *, read=None, out=None, only: str | None = None) -> dict:
    """Go back over labels already given, and keep, change or delete each. Still
    blind to the verifier. Shows text: for the owner's own terminal."""
    out = out or sys.stdout
    read = read or input
    conn.isolation_level = None          # every change commits as it is made
    ensure(conn)
    have = labels(conn)
    wanted = {"y": "supported", "n": "unsupported"}.get(only)
    # Same order as labelling, once per key, only what the owner asked to see.
    todo = [c for c in dict((c.key, c) for c in reversed(order(load_claims(conn)))).values()
            if c.key in have and (wanted is None or have[c.key] == wanted)][::-1]
    done = {"reviewed": 0, "changed": 0, "deleted": 0}
    if not todo:
        print("No labels to review" + (f" marked {only}" if only else "") + ".", file=out)
        return done
    print(REVIEW_INTRO, file=out)
    i = 0
    while i < len(todo):
        claim = todo[i]
        now = have[claim.key]            # each key comes up once, so this is still current
        print(f"\n— {i + 1} of {len(todo)} —   your label: "
              + ("y — the messages show it" if now == "supported" else "n — they do not"),
              file=out)
        print(f"\n  {claim.text}\n", file=out)
        for c in claim.cited:
            print(f"    [{c.number}] {c.speaker}: {c.text}", file=out)
        try:
            answer = read("\n  Keep, change or delete? [Enter/k, y, n, d, q] ").strip().lower()
        except EOFError:
            break
        if answer == "q":
            break
        if answer in ("", "k"):
            pass
        elif answer in ("y", "n"):
            new = "supported" if answer == "y" else "unsupported"
            if new != now:
                conn.execute("UPDATE gold_labels SET label = ?, labelled_at = ? WHERE claim_key = ?",
                             (new, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                              claim.key))
                have[claim.key] = new
                done["changed"] += 1
                print("  (changed)", file=out)
        elif answer == "d":
            conn.execute("DELETE FROM gold_labels WHERE claim_key = ?", (claim.key,))
            done["deleted"] += 1
            print("  (deleted: `ground --label` will ask it again)", file=out)
        else:
            print("  Type Enter, k, y, n, d or q.", file=out)
            continue
        done["reviewed"] += 1
        i += 1
    print(f"\n{done['reviewed']:,} reviewed: {done['changed']:,} changed, {done['deleted']:,}"
          " deleted. Re-run `memgraph ground` to fit and score with them.", file=out)
    return done
