"""Which build steps started and have not succeeded since.

A step's table being there does not mean the step worked: `ingest` commits its
tables and then checks how much text it could read, and `graph` and `shape`
check what they have just written. So each step is recorded here before it runs,
and the record is removed only when it returns 0. An error, Ctrl-C or a crash
all leave it, and `conscience start` runs that step again rather than skip it.

The steps built on it are recorded with it, because not every rebuild clears
them: the picks made from the last graph outlive a new one.

No record means nothing is known to be wrong. It is not a failure: a memory.db
from before this table existed is not rebuilt, which would clear its summaries.
"""

import sqlite3
from collections.abc import Callable, Iterable
from contextlib import closing

from conscience import db

TABLE = "unfinished_steps"


def _record(steps: Iterable[str]) -> None:
    # Never creates memory.db: a step that refuses to start leaves nothing behind.
    if not db.MEMORY_DB.exists():
        return
    with closing(db.open_memory(db.MEMORY_DB)) as conn, conn:
        conn.execute(f"CREATE TABLE IF NOT EXISTS {TABLE} (step TEXT PRIMARY KEY)")
        conn.executemany(f"INSERT OR IGNORE INTO {TABLE} VALUES (?)", [(s,) for s in steps])


def _clear(step: str) -> None:
    if not steps() & {step}:
        return
    with closing(db.open_memory(db.MEMORY_DB)) as conn, conn:
        conn.execute(f"DELETE FROM {TABLE} WHERE step = ?", (step,))


def steps() -> set[str]:
    """The steps not to be trusted. Read-only."""
    if not db.MEMORY_DB.exists():
        return set()
    with closing(sqlite3.connect(f"{db.MEMORY_DB.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (TABLE,)).fetchone():
            return set()
        return {step for (step,) in conn.execute(f"SELECT step FROM {TABLE}")}


def track(step: str, run: Callable[[], int], built_on_it: Iterable[str] = ()) -> int:
    """Run a step, recorded as unfinished until it returns 0."""
    affected = [step, *built_on_it]
    _record(affected)
    try:
        code = run()
    except BaseException:
        try:
            _record(affected)         # the first `ingest` makes memory.db: now it can be recorded
        except (sqlite3.Error, OSError):
            pass                      # the step's own error is the one to report
        raise
    if code == 0:
        _clear(step)
    else:
        _record(affected)
    return code
