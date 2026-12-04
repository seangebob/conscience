"""The graph's tables, and the rules that keep it honest.

Two rules are enforced by the database rather than by convention, because both
have already been violated once elsewhere in this project by code that looked
correct:

  1. An edge exists because of specific messages. `evidence` is a JSON array of
     message IDs and it may not be empty. An edge no message supports is an
     assertion about someone's life with nothing behind it.

  2. An undirected edge is stored once, in a fixed order. Storing it twice
     double-counts every relationship that uses it.

Evidence is a bounded sample, not the whole list: one relationship here has
4,000 messages behind it, and writing 4,000 IDs into a JSON array per edge
would make `memory.db` mostly duplicated integers. `evidence_count` carries the
real total, `evidence` carries IDs spread across the relationship's span so a
reader can check the beginning, the middle and the end.
"""

from conscience.db import sql_values

EVIDENCE_SAMPLE = 20       # IDs stored per edge; evidence_count holds the truth

NODE_KINDS = ("person", "place", "event")
# Undirected types are stored once, with the lower node id as the source.
EDGE_TYPES = {
    "messaged": "directed",      # a direct message from one person to another
    "co_present": "undirected",  # both posted in the same group chat
    "mentions": "directed",      # a person's message named a place
}
GAP_KINDS = ("sent_side_lost",)

SCHEMA = [
    f"""CREATE TABLE nodes (
        id        INTEGER PRIMARY KEY,
        kind      TEXT NOT NULL CHECK (kind IN {sql_values(NODE_KINDS)}),
        person_id INTEGER REFERENCES persons(id),   -- person nodes only
        label     TEXT NOT NULL,       -- what to show: a name, a handle, a place
        is_self   INTEGER NOT NULL DEFAULT 0 CHECK (is_self IN (0, 1)),
        CHECK ((kind = 'person') = (person_id IS NOT NULL))
    )""",
    # People are identified by who they are, not by what they are called: two
    # of the contacts here share a name. Places and events are the label.
    "CREATE UNIQUE INDEX nodes_person ON nodes (person_id) WHERE person_id IS NOT NULL",
    "CREATE UNIQUE INDEX nodes_label ON nodes (kind, label) WHERE person_id IS NULL",
    f"""CREATE TABLE edges (
        id             INTEGER PRIMARY KEY,
        source_id      INTEGER NOT NULL REFERENCES nodes(id),
        target_id      INTEGER NOT NULL REFERENCES nodes(id),
        type           TEXT NOT NULL CHECK (type IN {sql_values(EDGE_TYPES)}),
        weight         INTEGER NOT NULL CHECK (weight > 0),
        first_ts       INTEGER NOT NULL,
        last_ts        INTEGER NOT NULL,
        evidence       TEXT NOT NULL,   -- JSON array of message ids, sampled
        evidence_count INTEGER NOT NULL CHECK (evidence_count > 0),
        UNIQUE (source_id, target_id, type),
        CHECK (source_id != target_id),
        CHECK (json_array_length(evidence) > 0),
        CHECK (json_array_length(evidence) <= evidence_count),
        CHECK (first_ts <= last_ts),
        -- Undirected edges exist once, in one order, or every relationship
        -- using them is counted twice.
        CHECK (type NOT IN {sql_values(t for t, d in EDGE_TYPES.items() if d == 'undirected')}
               OR source_id < target_id)
    )""",
    "CREATE INDEX edges_source ON edges (source_id, type)",
    "CREATE INDEX edges_target ON edges (target_id, type)",
    # What the source is known to have lost. An edge that is absent because the
    # data never recorded it must not read as an absence of contact, so the
    # absence is written down, with the messages that prove something is gone.
    f"""CREATE TABLE graph_gaps (
        node_id  INTEGER NOT NULL REFERENCES nodes(id),
        kind     TEXT NOT NULL CHECK (kind IN {sql_values(GAP_KINDS)}),
        detail   TEXT NOT NULL,
        evidence TEXT NOT NULL,          -- JSON array of the lost message ids
        PRIMARY KEY (node_id, kind),
        CHECK (json_array_length(evidence) > 0)
    )""",
]
