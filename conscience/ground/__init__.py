# M7: check each narrated sentence against the messages it cites.

# Children first. M1, M2 and `narrate` make these stale; `ground` rebuilds them whole.
GROUND_OBJECTS = [
    ("table", "claim_checks"),
    ("table", "ground_runs"),
]


class ClaimsChanged(RuntimeError):
    # The sentences or labels changed while ground was checking, so nothing was kept.
    pass
