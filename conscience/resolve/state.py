"""The exact Contacts snapshots and owner corrections consumed by M2."""

import hashlib
import json
from pathlib import Path

from conscience.resolve.contacts import contact_db_paths

SCHEMA = """CREATE TABLE IF NOT EXISTS resolution_inputs (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    contacts_sha256 TEXT NOT NULL,
    overrides_sha256 TEXT
)"""


def digest(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def fingerprints(contacts_dir: Path, overrides: Path) -> tuple[str, str | None]:
    contacts = {path.name: digest(path) for path in contact_db_paths(contacts_dir)}
    return json.dumps(contacts, sort_keys=True), digest(overrides) if overrides.exists() else None


def record(conn, inputs: tuple[str, str | None]) -> None:
    conn.execute(SCHEMA)
    conn.execute("INSERT OR REPLACE INTO resolution_inputs VALUES (1, ?, ?)", inputs)
