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

A label answers for the messages as they were shown, so it is filed with
them: gold_answers holds each label under the claim's key and a fingerprint of
what labelling showed (the judge's evidence hash, no text). A label counts
only for a current sentence (see evidence.py) showing that same evidence. The
same words citing the same messages can be shown two ways (a group chat names
each person's messages its own way): each showing is its own question, with
its own label. A sentence narrated again from messages that now read
differently is asked again; until its sentence is current, a label waits.

gold_labels keeps one row per key, the latest label given: it is where labels
from before the fingerprints live. Such a label is vouched for only where
what it was given on can be shown: its sentence's narration is no newer than
the label, that narration's prompt is word for word what the messages give
now (its digest), and only one showing of its words is current. Then it is
filed with that evidence; otherwise it comes up again in `ground --label`.
"""

import hashlib
import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime, timezone

from conscience.ground import judge as judges
from conscience.ground.evidence import Claim, claims as load_claims

LABELS = ("supported", "unsupported")
TARGET = 100          # the milestone asks for 50–100; M7.4 needs 50 to calibrate at all
MINIMUM = 50

GOLD_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS gold_labels (
        claim_key   TEXT PRIMARY KEY,
        label       TEXT NOT NULL CHECK (label IN ('supported', 'unsupported')),
        labelled_at TEXT NOT NULL
    )""",
    # Each label with the evidence it was given on: a hash of the cited
    # messages as shown, no text. One per showing of a key's words.
    """CREATE TABLE IF NOT EXISTS gold_answers (
        claim_key     TEXT NOT NULL,
        evidence_hash TEXT NOT NULL,
        label         TEXT NOT NULL CHECK (label IN ('supported', 'unsupported')),
        labelled_at   TEXT NOT NULL,
        PRIMARY KEY (claim_key, evidence_hash)
    )""",
]
PERSISTENT = ("gold_labels", "gold_answers")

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


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _place(c: Claim) -> tuple:
    return (c.person_id, c.chat_kind, c.position)


def _unit(c: Claim) -> tuple[str, str]:
    """What one label answers for: these words, with their messages shown this way."""
    return (c.key, judges.evidence_hash(c))


def _stored(conn: sqlite3.Connection) -> tuple[dict, dict]:
    """Labels from before fingerprints, key -> (label, labelled_at), and every
    label filed with its evidence, (key, fingerprint) -> label. Works
    read-only: a database without the tables yet has neither."""
    have = {n for (n,) in conn.execute(
        "SELECT name FROM sqlite_master WHERE name IN ('gold_labels', 'gold_answers')")}
    answers = {(k, h): label for k, h, label in conn.execute(
        "SELECT claim_key, evidence_hash, label FROM gold_answers")} \
        if "gold_answers" in have else {}
    answered = {k for k, _ in answers}
    old = {k: (label, at) for k, label, at in conn.execute(
        "SELECT claim_key, label, labelled_at FROM gold_labels") if k not in answered} \
        if "gold_labels" in have else {}
    return old, answers


def _vouched(conn: sqlite3.Connection, found: list[Claim], old: dict) -> dict[str, str]:
    """For each label from before fingerprints that can be vouched for (see the
    module's notes): the fingerprint of the evidence it was given on."""
    if not old:
        return {}
    from conscience.narrate.prompt import build   # here: only older databases need it

    made = {(p, k): (d, c) for p, k, d, c in conn.execute(
        "SELECT person_id, chat_kind, prompt_digest, created_at FROM narrations")}
    now: dict[tuple, str | None] = {}
    shown: dict[str, set[str]] = {}
    for c in found:
        if not c.current or c.key not in old:
            continue
        shown.setdefault(c.key, set())
        rel = (c.person_id, c.chat_kind)
        if rel not in now:
            prompt = build(conn, *rel)
            now[rel] = prompt.digest if prompt else None
        digest, created = made.get(rel, (None, None))
        ok = digest and digest == now[rel] and created <= old[c.key][1]
        shown[c.key].add(judges.evidence_hash(c) if ok else "")
    # Two showings of its words could each be what the label answered for (or
    # one cannot be vouched for): nothing says which, so it is asked again.
    return {key: next(iter(h)) for key, h in shown.items() if len(h) == 1 and "" not in h}


def _units(conn: sqlite3.Connection, found: list[Claim]) -> tuple[dict, dict, set]:
    """Each current sentence a label answers for, (person, chat kind, position)
    -> label; each showing still to label, (key, fingerprint) -> its first
    sentence in labelling order; and every key that carries a label."""
    old, answers = _stored(conn)
    vouched = _vouched(conn, found, old)
    matched, pending = {}, {}
    for c in order(found):
        if not c.current:
            continue
        unit = _unit(c)
        label = answers.get(unit) or (old[c.key][0] if vouched.get(c.key) == unit[1] else None)
        if label:
            matched[_place(c)] = label
        else:
            pending.setdefault(unit, c)
    return matched, pending, {k for k, _ in answers} | set(old)


def matching(conn: sqlite3.Connection, found: list[Claim] | None = None) -> dict[tuple, str]:
    """Each current sentence a label answers for, (person, chat kind, position)
    -> label: the one showing the evidence the label was given on."""
    return _units(conn, load_claims(conn) if found is None else found)[0]


def pending(conn: sqlite3.Connection, found: list[Claim] | None = None) -> list[Claim]:
    """The current sentences still to label, once per showing, in labelling
    order: what `ground --label` asks, and what the review file waits on."""
    return list(_units(conn, load_claims(conn) if found is None else found)[1].values())


def sort(conn: sqlite3.Connection, found: list[Claim] | None = None) -> dict:
    """`valid`, key -> label, for words whose current showing carries its
    label; `review`, key -> label (or None), for words labelled before that
    have a showing still to label; `waiting`, how many labelled words have no
    current sentence."""
    found = load_claims(conn) if found is None else found
    matched, todo, labelled = _units(conn, found)
    by_place = {_place(c): c for c in found}
    valid = {by_place[p].key: label for p, label in matched.items()}
    old, answers = _stored(conn)
    before = {k: label for (k, _), label in answers.items()} | {k: v[0] for k, v in old.items()}
    review = {key: before.get(key) for key, _ in todo if key in labelled}
    return {"valid": valid, "review": review,
            "waiting": len(labelled - {c.key for c in found if c.current})}


def labels(conn: sqlite3.Connection, found: list[Claim] | None = None) -> dict[str, str]:
    """The labels that count, by key: on a current sentence, given on what it shows."""
    return sort(conn, found)["valid"]


def record(conn: sqlite3.Connection, found: list[Claim]) -> int:
    """File each label from before fingerprints, where it can be vouched for,
    with the evidence its sentence shows. Returns how many were filed. Another
    run may have filed the same label between this one reading it and writing
    it: the answer already there stands, and this one is not written again."""
    ensure(conn)
    old, _ = _stored(conn)
    rows = [(key, shows, *old[key]) for key, shows in _vouched(conn, found, old).items()]
    filed = 0
    for row in rows:
        filed += conn.execute("INSERT OR IGNORE INTO gold_answers (claim_key, evidence_hash,"
                              " label, labelled_at) VALUES (?, ?, ?, ?)", row).rowcount
    return filed


@contextmanager
def _together(conn: sqlite3.Connection):
    """A label's rows change as one, or not at all: a label without the
    evidence it was given on would count for evidence it was not given on."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _give(conn: sqlite3.Connection, claim: Claim, label: str) -> None:
    """File a label with the evidence it was given on, and as the key's latest."""
    with _together(conn):
        now = _now()
        conn.execute("INSERT OR REPLACE INTO gold_answers (claim_key, evidence_hash, label,"
                     " labelled_at) VALUES (?, ?, ?, ?)", (*_unit(claim), label, now))
        conn.execute("INSERT OR REPLACE INTO gold_labels (claim_key, label, labelled_at)"
                     " VALUES (?, ?, ?)", (claim.key, label, now))


def _take_back(conn: sqlite3.Connection, claim: Claim) -> None:
    """Delete the label on this showing; the key's latest goes with its last label."""
    with _together(conn):
        conn.execute("DELETE FROM gold_answers WHERE claim_key = ? AND evidence_hash = ?",
                     _unit(claim))
        if not conn.execute("SELECT 1 FROM gold_answers WHERE claim_key = ?",
                            (claim.key,)).fetchone():
            conn.execute("DELETE FROM gold_labels WHERE claim_key = ?", (claim.key,))


def order(found: list[Claim]) -> list[Claim]:
    """A fixed shuffle: spread across relationships, the same on every session."""
    return sorted(found, key=lambda c: hashlib.sha256(c.key.encode()).hexdigest())


def counts(conn: sqlite3.Connection, found: list[Claim] | None = None) -> dict:
    """How many showings of the current sentences carry a label that counts, and
    of which kind; how many were labelled before and are to label again; how
    many labelled words wait for their sentence. Counts only."""
    found = load_claims(conn) if found is None else found
    matched, todo, labelled = _units(conn, found)
    given = {_unit(c): matched[_place(c)] for c in found if _place(c) in matched}
    values = list(given.values())
    return {"labelled": len(values), "supported": values.count("supported"),
            "unsupported": values.count("unsupported"),
            "review": sum(key in labelled for key, _ in todo),
            "waiting": len(labelled - {c.key for c in found if c.current})}


def _held(conn: sqlite3.Connection, claim: Claim) -> tuple:
    """This showing's label and the key's latest, as they stand, for undo."""
    return (conn.execute("SELECT label, labelled_at FROM gold_answers WHERE claim_key = ?"
                         " AND evidence_hash = ?", _unit(claim)).fetchone(),
            conn.execute("SELECT label, labelled_at FROM gold_labels WHERE claim_key = ?",
                         (claim.key,)).fetchone())


def _put_back(conn: sqlite3.Connection, claim: Claim, held: tuple) -> None:
    answer, latest = held
    with _together(conn):
        conn.execute("DELETE FROM gold_answers WHERE claim_key = ? AND evidence_hash = ?",
                     _unit(claim))
        conn.execute("DELETE FROM gold_labels WHERE claim_key = ?", (claim.key,))
        if answer:
            conn.execute("INSERT INTO gold_answers (claim_key, evidence_hash, label, labelled_at)"
                         " VALUES (?, ?, ?, ?)", (*_unit(claim), *answer))
        if latest:
            conn.execute("INSERT INTO gold_labels (claim_key, label, labelled_at)"
                         " VALUES (?, ?, ?)", (claim.key, *latest))


def session(conn: sqlite3.Connection, *, read=None, out=None, limit: int | None = None) -> int:
    """Ask the owner about every current sentence still to label, once per
    showing, until they stop. Shows text: for the owner's own terminal.
    Returns how many labels were given."""
    out = out or sys.stdout
    read = read or input                 # looked up now, not when this was defined
    conn.isolation_level = None          # every label commits as it is given
    ensure(conn)
    found = load_claims(conn)
    record(conn, found)
    matched, todo_units, labelled = _units(conn, found)
    # One question per showing: the same sentence citing the same messages,
    # shown the same way in two narrations, is asked once. A sentence not
    # current waits: what it shows is not what its messages say now.
    todo = list(todo_units.values())
    done = len(matched)
    # An answer labels every current sentence showing the same: count them all.
    covers: dict[tuple, int] = {}
    for c in found:
        if c.current:
            covers[_unit(c)] = covers.get(_unit(c), 0) + 1
    covered = lambda: sum(covers[_unit(c)] for c, _, _ in added)  # noqa: E731
    if not found:
        print("No sentences to label: `conscience narrate` has kept none yet.", file=out)
        return 0
    stale = len({c.key for c in found if not c.current})
    waits = (f"; {stale:,} wait until `conscience narrate` writes them again (the messages they"
             " cite read differently now)") if stale else ""
    if not todo:
        print(("Every current sentence is labelled" + waits + ".") if stale else
              f"Every one of the {len(found):,} sentences is labelled.", file=out)
        return 0
    print(INTRO, file=out)
    if stale:
        print(f"Not asked: {waits[2:]}.", file=out)
    again = sum(c.key in labelled for c in todo)
    if again:
        print(f"{again:,} come up again: you labelled their words before, with the messages"
              " shown differently.", file=out)
    added: list[tuple[Claim, int, tuple]] = []   # (sentence, where in `todo`, rows before)
    i = 0
    while i < len(todo) and (limit is None or len(added) < limit):
        claim = todo[i]
        print(f"\n— {done + covered() + 1} of {min(TARGET, len(found))} —", file=out)
        if claim.key in labelled:
            print("  (you labelled this sentence before, with its messages shown differently:"
                  " label it as shown here)", file=out)
        print(f"\n  {claim.text}\n", file=out)
        print(claim.shown("    "), file=out)
        try:
            answer = read("\n  Do these messages show it? [y/n/s/u/q] ").strip().lower()
        except EOFError:
            break
        if answer == "q":
            break
        if answer == "u":
            if added:
                undone, i, before = added.pop()   # back to it; skips since come round again
                _put_back(conn, undone, before)
                print("  (last label undone)", file=out)
            else:
                print("  (nothing to undo this session)", file=out)
            continue
        if answer in ("y", "n"):
            before = _held(conn, claim)
            _give(conn, claim, "supported" if answer == "y" else "unsupported")
            added.append((claim, i, before))
        elif answer != "s":
            print("  Type y, n, s, u or q.", file=out)
            continue
        i += 1
    total = done + covered()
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
    found = load_claims(conn)
    record(conn, found)
    have = matching(conn, found)          # per sentence: the one each label was given on
    at = _place
    wanted = {"y": "supported", "n": "unsupported"}.get(only)
    # Same order as labelling, once per showing, only what the owner asked to see.
    todo = [c for c in dict((_unit(c), c) for c in reversed(order(found)) if at(c) in have
                            ).values() if wanted is None or have[at(c)] == wanted][::-1]
    done = {"reviewed": 0, "changed": 0, "deleted": 0}
    if not todo:
        print("No labels to review" + (f" marked {only}" if only else "") + ".", file=out)
        return done
    print(REVIEW_INTRO, file=out)
    i = 0
    while i < len(todo):
        claim = todo[i]
        now = have[at(claim)]            # each key comes up once, so this is still current
        print(f"\n— {i + 1} of {len(todo)} —   your label: "
              + ("y — the messages show it" if now == "supported" else "n — they do not"),
              file=out)
        print(f"\n  {claim.text}\n", file=out)
        print(claim.shown("    "), file=out)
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
                _give(conn, claim, new)
                have[at(claim)] = new
                done["changed"] += 1
                print("  (changed)", file=out)
        elif answer == "d":
            _take_back(conn, claim)
            done["deleted"] += 1
            print("  (deleted: `ground --label` will ask it again)", file=out)
        else:
            print("  Type Enter, k, y, n, d or q.", file=out)
            continue
        done["reviewed"] += 1
        i += 1
    print(f"\n{done['reviewed']:,} reviewed: {done['changed']:,} changed, {done['deleted']:,}"
          " deleted. Re-run `conscience ground` to fit and score with them.", file=out)
    return done
