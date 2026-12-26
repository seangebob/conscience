# M5: pick the few messages worth narrating for each relationship.

import sqlite3

# Children first. The embedding cache is left out on purpose: it is keyed by text, so it survives a
# re-ingest. M3's and M4's rebuilds drop the selections.
SELECTION_OBJECTS = [("table", "selections")]
RETRIEVE_OBJECTS = SELECTION_OBJECTS + [
    ("table", "window_messages"),
    ("table", "windows"),
]

# Kept across every rebuild, and why: see embed.py.
PERSISTENT = ("embedding_cache", "embedding_runs")


def drop_selections(conn: sqlite3.Connection) -> None:
    for kind, name in SELECTION_OBJECTS:
        conn.execute(f"DROP {kind.upper()} IF EXISTS {name}")


def drop_retrieve(conn: sqlite3.Connection) -> None:
    for kind, name in RETRIEVE_OBJECTS:
        conn.execute(f"DROP {kind.upper()} IF EXISTS {name}")
