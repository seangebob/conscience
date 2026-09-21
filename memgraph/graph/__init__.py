"""M3: people, places and the evidence connecting them.

The graph is derived from M2 and holds no opinion M2 did not already justify.
Re-running the build drops and rebuilds it, so it can never disagree with the
people it was built from.
"""

import sqlite3

# Children first: an edge points at nodes, a gap points at a node.
GRAPH_OBJECTS = [
    ("table", "edges"),
    ("table", "graph_gaps"),
    ("table", "nodes"),
]


def drop_graph(conn: sqlite3.Connection) -> None:
    for kind, name in GRAPH_OBJECTS:
        conn.execute(f"DROP {kind.upper()} IF EXISTS {name}")
