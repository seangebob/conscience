# Database access. Snapshots open read-only; everything derived goes into memory.db.

import os
import sqlite3
import subprocess
from pathlib import Path

# Outside the repo by default: a repo in a synced folder would upload the whole message history.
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
    # Why `path` is cloud-synced, or None if it is local. Symlinks are resolved first.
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
    # The sha256 of a file's bytes as they are now.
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
    # Open (creating if needed) memory.db. It holds message text, so never in a synced folder.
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
    # ('a', 'b') for a CHECK constraint, built from the Python constant so the two can't drift.
    return "(" + ", ".join("'" + str(v).replace("'", "''") + "'" for v in values) + ")"
