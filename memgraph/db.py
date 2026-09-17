"""Database access.

Snapshots (copies of chat.db and the Contacts DB) are opened read-only at the
SQLite level, so a bug in any later stage fails loudly instead of mutating the
source data. Everything derived goes into memory.db, the only writable store.
"""

import os
import sqlite3
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("MEMGRAPH_DATA_DIR", PROJECT_ROOT / "data"))
SNAPSHOT_DIR = DATA_DIR / "snapshots"
CHAT_DB = SNAPSHOT_DIR / "chat.db"
CONTACTS_DIR = SNAPSHOT_DIR / "contacts"
MEMORY_DB = DATA_DIR / "memory.db"


def open_snapshot(path: Path = CHAT_DB) -> sqlite3.Connection:
    """Open a snapshot read-only. Writes raise sqlite3.OperationalError."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(
            f"No snapshot at {path}. Run scripts/snapshot.sh first."
        )
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def open_memory(path: Path = MEMORY_DB) -> sqlite3.Connection:
    """Open (creating if needed) the derived database."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn
