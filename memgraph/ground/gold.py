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

A label answers for the messages as they were shown, so it is tied to them:
gold_evidence keeps a fingerprint of what labelling showed (the judge's
evidence hash). A label counts only for a current sentence (see evidence.py)
showing that same evidence. If its sentence was narrated again from messages
that read differently, the label needs review: `ground --label` asks it again.
Until its sentence is current again, a label waits.

A label from before the fingerprints were kept is vouched for only where what
it was given on can be shown: its sentence's narration is no newer than the
label, and that narration's prompt is word for word what the messages give
now (its digest). Then the label was given on what the sentence shows today,
and is tied to it. Otherwise it comes up again in `ground --label`.
"""

import hashlib
import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime, timezone

from memgraph.ground import judge as judges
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
    # What each label was given on: a hash of the cited messages as shown, no text.
    """CREATE TABLE IF NOT EXISTS gold_evidence (
        claim_key     TEXT PRIMARY KEY,
        evidence_hash TEXT NOT NULL,
        recorded_at   TEXT NOT NULL
    )""",
]
PERSISTENT = ("gold_labels", "gold_evidence")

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


def _stored(conn: sqlite3.Connection) -> tuple[dict[str, str], dict[str, str]]:
    """Every label given, and the evidence each was given on. Works read-only:
    a database without the tables yet has neither."""
    have = {n for (n,) in conn.execute(
        "SELECT name FROM sqlite_master WHERE name IN ('gold_labels', 'gold_evidence')")}
    given = dict(conn.execute("SELECT claim_key, label FROM gold_labels")) \
        if "gold_labels" in have else {}
    on = dict(conn.execute("SELECT claim_key, evidence_hash FROM gold_evidence")) \
        if "gold_evidence" in have else {}
    return given, on


def _vouched(conn: sqlite3.Connection, found: list[Claim], given: dict, on: dict
             ) -> dict[str, set[str]]:
    """For each label from before fingerprints: the evidence it can be shown to
    have been given on (see the module's notes), as fingerprints."""
    old = {k for k in given if k not in on}
    if not old:
        return {}
    from memgraph.narrate.prompt import build   # here: only older databases need it

    when = dict(conn.execute("SELECT claim_key, labelled_at FROM gold_labels"))
    made = {(p, k): (d, c) for p, k, d, c in conn.execute(
        "SELECT person_id, chat_kind, prompt_digest, created_at FROM narrations")}
    now: dict[tuple, str | None] = {}
    out: dict[str, set[str]] = {}
    for c in found:
        if not c.current or c.key not in old:
            continue
        rel = (c.person_id, c.chat_kind)
        if rel not in now:
            prompt = build(conn, *rel)
            now[rel] = prompt.digest if prompt else None
        digest, created = made.get(rel, (None, None))
        if digest and digest == now[rel] and created <= when[c.key]:
            out.setdefault(c.key, set()).add(judges.evidence_hash(c))
    # Two sentences with that key, showing different evidence, could each be
    # what the label answered for: nothing says which, so it is asked again.
    return {key: shown for key, shown in out.items() if len(shown) == 1}


def state(conn: sqlite3.Connection) -> str:
    """Every label and fingerprint as they stand, as one hash: what a fit used."""
    given, on = _stored(conn)
    return hashlib.sha256(repr((sorted(given.items()), sorted(on.items()))).encode()).hexdigest()


def sort(conn: sqlite3.Connection, found: list[Claim] | None = None) -> dict:
    """Each label given, sorted: `valid` (key -> label) for a current sentence
    showing the evidence it was given on (or given before that was kept),
    `review` (key -> label) for a current sentence now showing other evidence,
    or for one from before fingerprints that cannot be vouched for, and
    `waiting` for the rest."""
    found = load_claims(conn) if found is None else found
    given, on = _stored(conn)
    vouched = _vouched(conn, found, given, on)
    shown: dict[str, set[str]] = {}
    for c in found:
        if c.current:
            shown.setdefault(c.key, set()).add(judges.evidence_hash(c))
    valid, review = {}, {}
    for key, label in given.items():
        if key not in shown:
            continue
        if (on[key] in shown[key]) if key in on else (vouched.get(key, set()) & shown[key]):
            valid[key] = label
        else:
            review[key] = label
    return {"valid": valid, "review": review, "waiting": len(given) - len(valid) - len(review)}


def matching(conn: sqlite3.Connection, found: list[Claim] | None = None) -> dict[tuple, str]:
    """Each current sentence a label answers for, (person, chat kind, position)
    -> label: one showing the evidence the label was given on. Two sentences
    can share a key (the same words citing the same messages) yet show
    different evidence (a name in one, "someone else" in the other): the label
    is the owner's answer about one of them only."""
    found = load_claims(conn) if found is None else found
    given, on = _stored(conn)
    vouched = _vouched(conn, found, given, on)
    out = {}
    for c in found:
        if not (c.current and c.key in given):
            continue
        shows = judges.evidence_hash(c)
        if (on[c.key] == shows) if c.key in on else (shows in vouched.get(c.key, set())):
            out[(c.person_id, c.chat_kind, c.position)] = given[c.key]
    return out


def labels(conn: sqlite3.Connection, found: list[Claim] | None = None) -> dict[str, str]:
    """The labels that count: on a current sentence, given on what it shows."""
    return sort(conn, found)["valid"]


def record(conn: sqlite3.Connection, found: list[Claim]) -> int:
    """Tie each label from before fingerprints were kept, where it can be
    vouched for, to the evidence its sentence shows. Returns how many were tied."""
    ensure(conn)
    given, on = _stored(conn)
    vouched = _vouched(conn, found, given, on)
    rows = {c.key: (c.key, judges.evidence_hash(c), _now()) for c in found
            if judges.evidence_hash(c) in vouched.get(c.key, set())}
    conn.executemany("INSERT INTO gold_evidence (claim_key, evidence_hash, recorded_at)"
                     " VALUES (?, ?, ?)", list(rows.values()))
    return len(rows)


@contextmanager
def _together(conn: sqlite3.Connection):
    """A label and its fingerprint change as one, or not at all: a label whose
    fingerprint failed to write would count for evidence it was not given on."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _give(conn: sqlite3.Connection, claim: Claim, label: str) -> None:
    """Store a label and the evidence it was given on, together."""
    with _together(conn):
        _write(conn, claim, label)


def _write(conn: sqlite3.Connection, claim: Claim, label: str) -> None:
    now = _now()
    conn.execute("INSERT OR REPLACE INTO gold_labels (claim_key, label, labelled_at)"
                 " VALUES (?, ?, ?)", (claim.key, label, now))
    conn.execute("INSERT OR REPLACE INTO gold_evidence (claim_key, evidence_hash, recorded_at)"
                 " VALUES (?, ?, ?)", (claim.key, judges.evidence_hash(claim), now))


def order(found: list[Claim]) -> list[Claim]:
    """A fixed shuffle: spread across relationships, the same on every session."""
    return sorted(found, key=lambda c: hashlib.sha256(c.key.encode()).hexdigest())


def counts(conn: sqlite3.Connection, found: list[Claim] | None = None) -> dict:
    """How many of the current sentences carry a label that counts, and of which
    kind; how many need review, and how many wait for their sentence. Counts only."""
    sorted_ = sort(conn, found)
    current = list(sorted_["valid"].values())
    return {"labelled": len(current), "supported": current.count("supported"),
            "unsupported": current.count("unsupported"),
            "review": len(sorted_["review"]),
            "waiting": sorted_["waiting"]}           # for sentences not narrated just now


def _held(conn: sqlite3.Connection, key: str) -> tuple:
    """A key's label and evidence rows as they stand, for undo."""
    return (conn.execute("SELECT label, labelled_at FROM gold_labels WHERE claim_key = ?",
                         (key,)).fetchone(),
            conn.execute("SELECT evidence_hash, recorded_at FROM gold_evidence"
                         " WHERE claim_key = ?", (key,)).fetchone())


def _put_back(conn: sqlite3.Connection, key: str, held: tuple) -> None:
    with _together(conn):
        _restore(conn, key, held)


def _restore(conn: sqlite3.Connection, key: str, held: tuple) -> None:
    label, evidence = held
    conn.execute("DELETE FROM gold_labels WHERE claim_key = ?", (key,))
    conn.execute("DELETE FROM gold_evidence WHERE claim_key = ?", (key,))
    if label:
        conn.execute("INSERT INTO gold_labels (claim_key, label, labelled_at) VALUES (?, ?, ?)",
                     (key, *label))
    if evidence:
        conn.execute("INSERT INTO gold_evidence (claim_key, evidence_hash, recorded_at)"
                     " VALUES (?, ?, ?)", (key, *evidence))


def session(conn: sqlite3.Connection, *, read=None, out=None, limit: int | None = None) -> int:
    """Ask the owner about unlabelled sentences, and labels whose messages now
    read differently, until they stop. Shows text: for the owner's own
    terminal. Returns how many labels were given."""
    out = out or sys.stdout
    read = read or input                 # looked up now, not when this was defined
    conn.isolation_level = None          # every label commits as it is given
    ensure(conn)
    found = load_claims(conn)
    record(conn, found)
    sorted_ = sort(conn, found)
    have, again = sorted_["valid"], sorted_["review"]
    # One label per key: the same sentence citing the same messages in two
    # narrations (direct and group, say) is one question, asked once. A
    # sentence not current waits: what it shows is not what its messages say.
    todo = list({c.key: c for c in reversed(order(found))
                 if c.current and c.key not in have}.values())[::-1]
    done = sum(c.key in have for c in found)
    if not found:
        print("No sentences to label: `memgraph narrate` has kept none yet.", file=out)
        return 0
    stale = len({c.key for c in found if not c.current})
    waits = (f"; {stale:,} wait until `memgraph narrate` writes them again (the messages they"
             " cite read differently now)") if stale else ""
    if not todo:
        print(("Every current sentence is labelled" + waits + ".") if stale else
              f"Every one of the {len(found):,} sentences is labelled.", file=out)
        return 0
    print(INTRO, file=out)
    if stale:
        print(f"Not asked: {waits[2:]}.", file=out)
    if again:
        print(f"{len(again):,} of your labels come up again: the messages their sentences cite"
              " read differently now.", file=out)
    added: list[tuple[str, int, tuple]] = []   # (key, where in `todo`, rows before), for undo
    i = 0
    while i < len(todo) and (limit is None or len(added) < limit):
        claim = todo[i]
        print(f"\n— {done + len(added) + 1} of {min(TARGET, len(found))} —", file=out)
        if claim.key in again:
            print("  (you labelled this " + ("y" if again[claim.key] == "supported" else "n")
                  + " before; the messages it cites have changed since)", file=out)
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
                key, i, before = added.pop()   # back to it; anything skipped since comes round again
                _put_back(conn, key, before)
                print("  (last label undone)", file=out)
            else:
                print("  (nothing to undo this session)", file=out)
            continue
        if answer in ("y", "n"):
            before = _held(conn, claim.key)
            _give(conn, claim, "supported" if answer == "y" else "unsupported")
            added.append((claim.key, i, before))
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
    found = load_claims(conn)
    record(conn, found)
    have = matching(conn, found)          # per sentence: the one each label was given on
    at = lambda c: (c.person_id, c.chat_kind, c.position)  # noqa: E731
    wanted = {"y": "supported", "n": "unsupported"}.get(only)
    # Same order as labelling, once per key, only what the owner asked to see.
    todo = [c for c in dict((c.key, c) for c in reversed(order(found)) if at(c) in have).values()
            if wanted is None or have[at(c)] == wanted][::-1]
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
            with _together(conn):
                conn.execute("DELETE FROM gold_labels WHERE claim_key = ?", (claim.key,))
                conn.execute("DELETE FROM gold_evidence WHERE claim_key = ?", (claim.key,))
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
