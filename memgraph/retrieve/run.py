"""M5 as one step: windows, their vectors, and the picks — replaced together.

The windows and the picks are derived tables, rebuilt from scratch each run,
but the picks are what M6 narrates from: they must never be lost to a run
that fails half way. Embedding is the slow part, and the part that can fail
(a model that will not load, a batch it cannot do), so it runs between two
transactions that leave the last picks standing:

  1. The new windows are built and their texts read inside a transaction
     that is then rolled back: the old windows and picks are untouched.
  2. Every text without a usable vector is embedded into the cache, which
     outlives every rebuild. Each batch commits as it is made, so a failure
     keeps what was made for the next try.
  3. One transaction rebuilds the windows, checks they need exactly the texts
     just embedded, prunes the cache, and picks. Only its COMMIT replaces the
     last windows and picks, and a failure anywhere in it leaves them.
"""

import sqlite3

from memgraph.retrieve import embed, select, windows


class MessagesChanged(RuntimeError):
    """The messages changed between embedding and picking: nothing was replaced."""


def retrieve(conn: sqlite3.Connection, embedder) -> tuple[dict, dict, dict]:
    """Rebuild windows, embed what they need, and pick; the last windows and
    picks stand until all of it has worked. Returns the three reports."""
    conn.isolation_level = None
    conn.execute("BEGIN IMMEDIATE")
    try:
        windows.build_windows(conn, manage_transaction=False)
        needed = windows.texts(conn)
    finally:
        conn.execute("ROLLBACK")                  # only the texts were wanted
    made = embed.embed_texts(conn, embedder, needed)
    conn.execute("BEGIN IMMEDIATE")
    try:
        built = windows.build_windows(conn, manage_transaction=False)
        if windows.texts(conn) != needed:
            raise MessagesChanged("the messages changed while they were being embedded"
                                  " (was `memgraph ingest` running?). The last windows and"
                                  " picks are kept: run `memgraph retrieve` again.")
        embedded = embed.finish(conn, embedder, made, manage_transaction=False)
        picked = select.build_selections(conn, model_id=embedder.model_id,
                                         manage_transaction=False)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return built, embedded, picked
