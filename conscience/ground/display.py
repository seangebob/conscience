"""Owner-facing view of M7: what the verifier caught, and where it disagrees with you.

For the owner's own terminal only — it prints what a model wrote and the
messages behind it. This is where the milestone's "3–5 real examples of caught
fabrications" come from: the owner reads them here and decides which to quote.

Disagreements are shown as well as catches, and say whether the label was one
the fit was scored on: a verifier is described by its misses as much as by
what it found.
"""

import sqlite3
import sys

from conscience.ground import gold
from conscience.ground.calibrate import held_out
from conscience.ground.checks import calibration_current, verifier_passes
from conscience.ground.evidence import claims as load_claims
from conscience.signal.display import _who


def _show(conn, claim, why: str, out) -> None:
    print(f"\n  {_who(conn, claim.person_id)} ({claim.chat_kind}) — {why}", file=out)
    print(f"  {claim.text}", file=out)
    print(claim.shown("      "), file=out)


def _why(similarity: float, judge: str | None, tier: int) -> str:
    if tier == 1:
        return f"similarity {similarity:.2f}"
    said = {"yes": "the judge said yes", "no": "the judge said no"}.get(
        judge, "the judge gave no yes or no")
    return f"{said}, similarity {similarity:.2f}"


def show_examples(conn: sqlite3.Connection, n: int = 5, out=None) -> int:
    out = out or sys.stdout
    checks = {(p, k, pos): (s, j, t, v) for p, k, pos, s, j, t, v in conn.execute(
        "SELECT person_id, chat_kind, position, similarity, judge, tier, verdict"
        " FROM claim_checks")}
    every = load_claims(conn)
    found = [c for c in every if (c.person_id, c.chat_kind, c.position) in checks]
    if not found:
        print("Nothing checked yet. Run `uv run python -m conscience ground` first.", file=out)
        return 0
    at = lambda c: checks[(c.person_id, c.chat_kind, c.position)]  # noqa: E731

    # Yours first: whatever the verifier can do, these are sentences a person read
    # against their sources and found unsupported — the examples worth quoting.
    have = gold.matching(conn, found)
    mine = lambda c: have.get((c.person_id, c.chat_kind, c.position))  # noqa: E731
    yours = [c for c in found if mine(c) == "unsupported"]
    print(f"Sentences YOU labelled as not shown by the messages they cite: {len(yours):,} of"
          f" {sum(mine(c) is not None for c in found):,} labelled", file=out)
    for c in yours:
        _show(conn, c, "you said not shown", out)

    passes = verifier_passes(conn)
    # A pass or fail is about the labels it was scored on: unless they are
    # exactly the ones there now, it says nothing until `ground` runs again.
    stale = passes is not None and not calibration_current(conn, every)
    if stale:
        passes = None
    caught = sorted((c for c in found if at(c)[3] == "unsupported"),
                    key=lambda c: (at(c)[2], at(c)[0]))
    title = "Caught by the verifier" if passes else (
        "Flagged by the verifier — NOT caught fabrications, because it "
        + ("is not known to be calibrated to your labels as they are now (run `uv run python -m"
           " conscience ground` again)" if stale else
           "is below the bar" if passes is False else "is not calibrated to your labels yet"))
    print(f"\n\n{title}: {len(caught):,} of {len(found):,}"
          + (f", the first {min(n, len(caught))} shown" if len(caught) > n else ""), file=out)
    for c in caught[:n]:
        s, j, t, _ = at(c)
        _show(conn, c, _why(s, j, t), out)

    wrong = [c for c in found if mine(c) is not None and at(c)[3] != mine(c)]
    print(f"\n\nWhere the verifier and your labels disagree: {len(wrong):,} of"
          f" {sum(mine(c) is not None for c in found):,} labelled", file=out)
    for c in wrong[:n]:
        s, j, t, v = at(c)
        # Not the run's own labels: this one may never have been in it.
        side = "" if stale else ("; a label it was scored on" if held_out(c.key) else
                                 "; a label it was fitted to")
        said = "shown" if mine(c) == "supported" else "not shown"
        _show(conn, c, f"you said {said}, it said {v} ({_why(s, j, t)}){side}", out)
    print("\nQuote " + ("the catches you choose" if passes else
                        "from the sentences you labelled not shown")
          + " in docs/results.md, with the misses beside them.", file=out)
    return len(caught)
