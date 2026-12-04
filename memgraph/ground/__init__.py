"""M7: how much of what the narrator wrote is true of the messages it cites.

M6 guarantees every kept sentence cites messages the model was shown. That is
a guarantee about form, not truth: a sentence can cite the right messages and
still say something they do not. M7 checks each sentence against its cited
messages, in two tiers, and reports the rate at which it found sentences the
messages do not support — calibrated against the owner's own labels, because
an uncalibrated verifier turns an unknown into a false claim of rigour.

Called `ground` (as in groundedness) rather than `verify`: `memgraph verify`
already means "check the invariants", and one word meaning two things is how
a reader ends up trusting the wrong report.
"""

import sqlite3

# Children first. Checks name people (M2) and are made from claims (M6), so
# rebuilding M1, M2 — or re-running `narrate` — makes them stale; M1 and M2
# drop them, and `ground` rebuilds them whole on every run.
GROUND_OBJECTS = [
    ("table", "claim_checks"),
    ("table", "ground_runs"),
]


def drop_ground(conn: sqlite3.Connection) -> None:
    for kind, name in GROUND_OBJECTS:
        conn.execute(f"DROP {kind.upper()} IF EXISTS {name}")


class ClaimsChanged(RuntimeError):
    """The sentences, or the owner's labels, changed while ground was checking:
    its verdicts and fit were not kept."""
