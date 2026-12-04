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

# Everything this layer owns, for the layers underneath it to tear down. The
# graph is derived from M2's people and M1's messages, so rebuilding either
# must remove it: `nodes.person_id` points at `persons`, and a message id in
# `evidence` means nothing once the messages have been renumbered. M1 and M2
# import this rather than keeping their own copy of the names, because a second
# copy is how a teardown list goes quietly out of date.
ALL_OBJECTS = GRAPH_OBJECTS + [("table", "place_mentions"),
                               ("table", "place_candidates")]


def drop_graph(conn: sqlite3.Connection) -> None:
    """Drop the graph proper, keeping the extracted places it was built from."""
    for kind, name in GRAPH_OBJECTS:
        conn.execute(f"DROP {kind.upper()} IF EXISTS {name}")
