"""Database access.

Snapshots (copies of chat.db and the Contacts DB) are opened read-only at the
SQLite level, so a bug in any later stage fails loudly instead of mutating the
source data. Everything derived goes into memory.db, the only writable store.
"""

import os
import sqlite3
import subprocess
from pathlib import Path

# Personal data lives outside the repo by default: the repo may sit in a
# cloud-synced folder (~/Documents is iCloud-synced on many Macs), and a
# snapshot there would upload the whole message history.
DEFAULT_DATA_DIR = Path.home() / "Library" / "Application Support" / "conscience"
DATA_DIR = Path(os.environ.get("CONSCIENCE_DATA_DIR", DEFAULT_DATA_DIR))
SNAPSHOT_DIR = DATA_DIR / "snapshots"
CHAT_DB = SNAPSHOT_DIR / "chat.db"
CONTACTS_DIR = SNAPSHOT_DIR / "contacts"
MEMORY_DB = DATA_DIR / "memory.db"
OVERRIDES = DATA_DIR / "overrides.toml"   # your corrections (M2.7); holds handles, so it lives with the data


# Set on folders managed by a File Provider: iCloud Drive (incl. Desktop &
# Documents sync), Dropbox, Google Drive, OneDrive.
SYNC_MARKER = "com.apple.file-provider-domain-id"
_SYNCED_DIRS = ("/Library/Mobile Documents/", "/Library/CloudStorage/")


class SyncedLocationError(RuntimeError):
    pass


def synced_location(path: Path) -> str | None:
    """Describe why `path` is cloud-synced, or return None if it is local.

    Symlinks are resolved first, so a local-looking link into a synced folder
    is still caught.
    """
    resolved = Path(path).expanduser().resolve()
    as_dir = f"{resolved}/"
    for synced in _SYNCED_DIRS:
        if synced in as_dir:
            return f"{resolved} is inside ~{synced.rstrip('/')}"
    for ancestor in (resolved, *resolved.parents):
        if not ancestor.exists():
            continue
        result = subprocess.run(
            ["xattr", "-p", SYNC_MARKER, str(ancestor)], capture_output=True, text=True
        )
        if result.returncode == 0 and result.stdout.strip():
            provider = result.stdout.strip().split("/")[0]
            return f"{ancestor} is synced by {provider}"
    return None


def ensure_local(path: Path) -> None:
    where = synced_location(path)
    if where:
        raise SyncedLocationError(
            f"refusing to store personal data in a cloud-synced folder: {where}. "
            "Set CONSCIENCE_DATA_DIR to a local path."
        )


def file_sha256(path: Path) -> str:
    """The sha256 of a file's bytes as they are now: what a snapshot's manifest
    and ingest_runs record, checked against the file itself."""
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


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
    """Open (creating if needed) the derived database.

    memory.db holds message text from M1 onward, so it gets the same
    never-in-a-synced-folder rule as the snapshots.
    """
    path = Path(path).expanduser().resolve()
    ensure_local(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # This is the data directory, including existing installations. Read-only
    # snapshots are private too: removing write bits alone never protected reads.
    path.parent.chmod(0o700)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = path.with_name(path.name + suffix)
        if sidecar.is_symlink():
            raise OSError(f"refusing a symlink database sidecar: {sidecar}")
        if sidecar.exists():
            sidecar.chmod(0o600)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def sql_values(values) -> str:
    """('a', 'b') for a CHECK constraint, from the tuple that declares them.

    Every CHECK that restricts a column to a set of words builds its list from
    the Python constant naming that set. Two copies of a list drift, and a
    source emitting a value its own contract allows would then fail ingest on a
    constraint written somewhere else.
    """
    return "(" + ", ".join("'" + str(v).replace("'", "''") + "'" for v in values) + ")"
