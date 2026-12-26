# M3: people, places and the evidence connecting them. Rebuilt whole from M2.

import sqlite3

# Children first: an edge points at nodes, a gap points at a node.
GRAPH_OBJECTS = [
    ("table", "place_lookup"),
    ("table", "place_options"),
    ("table", "place_coords"),
    ("table", "edges"),
    ("table", "graph_gaps"),
    ("table", "nodes"),
]

# Everything this layer owns, for M1 and M2 to tear down when they rebuild.
ALL_OBJECTS = GRAPH_OBJECTS + [("table", "place_mentions"),
                               ("table", "place_candidates")]


def drop_positions(conn: sqlite3.Connection) -> None:
    # Where the places are, keeping the places.
    for name in ("place_lookup", "place_options", "place_coords"):
        conn.execute(f"DROP TABLE IF EXISTS {name}")


def drop_graph(conn: sqlite3.Connection) -> None:
    # Drop the graph proper, keeping the extracted places it was built from.
    for kind, name in GRAPH_OBJECTS:
        conn.execute(f"DROP {kind.upper()} IF EXISTS {name}")
