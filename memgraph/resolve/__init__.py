"""M2: turn handles into people.

The steps build on each other — handle_keys -> contacts -> persons -> merge
suggestions — so re-running an early step invalidates everything after it.
That order lives here, once, instead of being implied by each module.
"""

import sqlite3

# Children first: dropping a table requires dropping whatever references it.
M2_OBJECTS = [
    ("table", "merge_suggestions"),
    ("view", "person_messages"),
    ("table", "person_handles"),
    ("table", "persons"),
    ("table", "contact_handles"),
    ("table", "contacts"),
    ("table", "handle_keys"),
]

# What each step invalidates, itself included.
DOWNSTREAM = {
    "handles": M2_OBJECTS,
    "contacts": M2_OBJECTS[:6],
    "people": M2_OBJECTS[:4],
    "suggest": M2_OBJECTS[:1],
}


def drop_downstream(conn: sqlite3.Connection, step: str) -> None:
    """Drop everything this step's output invalidates, in dependency order."""
    for kind, name in DOWNSTREAM[step]:
        conn.execute(f"DROP {kind.upper()} IF EXISTS {name}")
