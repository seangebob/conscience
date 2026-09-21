"""M2: turn handles into people.

The steps build on each other — handle_keys -> contacts -> persons -> merge
suggestions — so re-running an early step invalidates everything after it.
That order lives here, once, instead of being implied by each module.
"""

import sqlite3

from memgraph.graph import ALL_OBJECTS as GRAPH_OBJECTS

# Children first: dropping a table requires dropping whatever references it.
# M3's graph sits on top of these people, so it goes first: without it, every
# M2 step fails outright on the foreign key `nodes.person_id` holds.
M2_OBJECTS = GRAPH_OBJECTS + [
    ("table", "merge_suggestions"),
    ("table", "person_reciprocity"),
    ("view", "person_messages"),
    ("table", "person_handles"),
    ("table", "persons"),
    ("table", "contact_handles"),
    ("table", "contacts"),
    ("table", "handle_keys"),
]

# The last object each step builds. Everything before it in M2_OBJECTS was
# derived from it and cannot outlive it.
BUILDS = {
    "handles": "handle_keys",
    "contacts": "contacts",
    "people": "persons",
    "suggest": "merge_suggestions",
}


def downstream_of(step: str) -> list[tuple[str, str]]:
    """Every object invalidated by re-running this step, its own output last."""
    names = [name for _, name in M2_OBJECTS]
    return M2_OBJECTS[:names.index(BUILDS[step]) + 1]


DOWNSTREAM = {step: downstream_of(step) for step in BUILDS}


def drop_downstream(conn: sqlite3.Connection, step: str) -> None:
    """Drop everything this step's output invalidates, in dependency order."""
    for kind, name in DOWNSTREAM[step]:
        conn.execute(f"DROP {kind.upper()} IF EXISTS {name}")
