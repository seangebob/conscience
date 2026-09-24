"""M5: pick the handful of messages worth narrating for a relationship.

Conversations are cut into short windows, each window is embedded by a local
model, and a selection per relationship mixes the moments that matter to its
story — how it started, its busiest stretch, the changes M4 dated — keeping
them different enough from each other that a narrator is not handed five
versions of the same night.
"""

import sqlite3

# Children first. Windows point at people (M2) and quote message ids (M1), so
# rebuilding either must remove them. The embedding cache is deliberately not
# here: it is keyed by what a window says, not by any id, which is what lets a
# re-ingest — which renumbers every message — reuse every vector whose text is
# unchanged.
RETRIEVE_OBJECTS = [
    ("table", "window_messages"),
    ("table", "windows"),
]

# Kept across every rebuild, and why: see embed.py.
PERSISTENT = ("embedding_cache", "embedding_runs")


def drop_retrieve(conn: sqlite3.Connection) -> None:
    for kind, name in RETRIEVE_OBJECTS:
        conn.execute(f"DROP {kind.upper()} IF EXISTS {name}")
