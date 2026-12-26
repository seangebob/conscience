# M5 as one step. Embedding runs between two transactions, so the last windows and picks stand until
# the new ones pass their checks.

import sqlite3

from conscience.retrieve import embed, select, verify, windows
from conscience.retrieve.index import MissingVectors

KEPT = "The last windows and picks are kept: run `conscience retrieve` again."


class Interrupted(RuntimeError):
    # Something changed under the run: nothing was replaced, and running again is the fix.
    pass


class MessagesChanged(Interrupted):
    pass


class PicksFailed(RuntimeError):
    """The new picks failed M5's checks: nothing was replaced."""

    def __init__(self, findings):
        super().__init__("the new picks failed the checks above; the last windows and picks"
                         " are kept")
        self.findings = findings


def retrieve(conn: sqlite3.Connection, embedder) -> tuple[dict, dict, dict, list]:
    # Rebuild windows, embed what they need, and pick. Returns three reports and the checks'
    # findings.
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
                                  " (was `conscience ingest` running?). " + KEPT)
        embedded = embed.finish(conn, embedder, made, manage_transaction=False)
        try:
            picked = select.build_selections(conn, model_id=embedder.model_id,
                                             manage_transaction=False)
        except MissingVectors:
            raise Interrupted("the vectors just made were removed before picking (another"
                              " `conscience retrieve` ran, with another model?). " + KEPT
                              ) from None
        findings = verify.run_checks(conn, model_id=embedder.model_id, dim=embedder.dim)
        if any(not f.ok and not f.advisory for f in findings):
            raise PicksFailed(findings)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return built, embedded, picked, findings
