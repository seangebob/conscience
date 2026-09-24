"""M4: the shape of a relationship over time, with no model involved.

Built from M2's people and M1's timestamps. Like the graph, it is derived and
cannot outlive what it was derived from, so the layers underneath drop it.
"""

import sqlite3

# Children first: shapes, changepoints and weeks all belong to a relationship.
SIGNAL_OBJECTS = [
    ("table", "changepoints"),
    ("table", "shapes"),
    ("table", "relationship_weeks"),
    ("table", "relationships"),
]


def drop_signal(conn: sqlite3.Connection) -> None:
    for kind, name in SIGNAL_OBJECTS:
        conn.execute(f"DROP {kind.upper()} IF EXISTS {name}")
