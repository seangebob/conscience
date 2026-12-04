"""M2.2: read the macOS Contacts databases.

Contacts is the only place a handle acquires a name. It is read, never written,
and it is sparse: on this machine 46 contacts carry 44 phone numbers and 1
email, against 263 handles. Most people will therefore stay anonymous, which is
a fact about the data, not a failure of matching.

Numbers are stored in whatever form they were typed, so they go through the
same normalizer as message handles (M2.1) — otherwise `(613) 555-0123` in
Contacts never meets `+16135550123` in a message.
"""

import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from conscience.resolve import drop_downstream
from conscience.resolve.handles import EMAIL, PHONE, Identity, normalize

CONTACT_ENTITY = "ABCDContact"  # ZABCDRECORD also holds groups, containers, metadata

SCHEMA = [
    """CREATE TABLE contacts (
        id      INTEGER PRIMARY KEY,
        uid     TEXT NOT NULL UNIQUE,     -- ZUNIQUEID: stable across the account's DBs
        name    TEXT,                     -- NULL when the card has no usable name
        kind    TEXT NOT NULL CHECK (kind IN ('person', 'organization')),
        sources TEXT NOT NULL             -- which Contacts DB(s) it came from
    )""",
    """CREATE TABLE contact_handles (
        contact_id INTEGER NOT NULL REFERENCES contacts(id),
        key        TEXT NOT NULL,         -- same key space as handle_keys (M2.1)
        kind       TEXT NOT NULL,
        raw        TEXT NOT NULL,         -- as typed in Contacts
        label      TEXT,                  -- mobile / home / work, as Apple stores it
        PRIMARY KEY (contact_id, key)
    )""",
    "CREATE INDEX contact_handles_key ON contact_handles (key)",
]


@dataclass
class Contact:
    uid: str
    name: str | None
    kind: str = "person"
    sources: set[str] = field(default_factory=set)
    handles: dict[str, tuple[Identity, str, str | None]] = field(default_factory=dict)

    def add(self, identity: Identity, raw: str, label: str | None) -> None:
        self.handles.setdefault(identity.key, (identity, raw, label))


def contact_db_paths(directory: Path) -> list[Path]:
    return sorted(Path(directory).glob("*.abcddb")) if Path(directory).is_dir() else []


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _contact_entity_ids(conn: sqlite3.Connection) -> list[int] | None:
    """Z_ENT values for contacts; None means this legacy DB has no metadata."""
    if "Z_PRIMARYKEY" not in _tables(conn):
        return None
    return [r[0] for r in conn.execute(
        "SELECT Z_ENT FROM Z_PRIMARYKEY WHERE Z_NAME = ?", (CONTACT_ENTITY,))]


def _clean_name(first, last, nickname, organization) -> str | None:
    full = " ".join(part.strip() for part in (first, last) if part and part.strip())
    return full or (nickname or organization or "").strip() or None


def _messaging_identity(value: str, service, region: str | None) -> Identity:
    identity = normalize(value, region)
    if identity.kind in (PHONE, EMAIL) or not isinstance(service, str) or not service.strip():
        return identity
    scheme = re.sub(r"[^a-z0-9+.-]+", "-", service.strip().lower()).strip("-")
    return normalize(f"{scheme}:{value}", region) if scheme else identity


def read_db(path: Path, region: str | None = None) -> list[Contact]:
    """Read one .abcddb into Contact records. Unreadable or empty returns []."""
    conn = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
    try:
        tables = _tables(conn)
        if "ZABCDRECORD" not in tables:
            return []
        record_columns = {r[1] for r in conn.execute("PRAGMA table_info(ZABCDRECORD)")}
        if not {"Z_PK", "ZUNIQUEID"} <= record_columns:
            return []
        entities = _contact_entity_ids(conn)
        if entities == []:
            return []
        if entities is not None and "Z_ENT" not in record_columns:
            return []
        where = (f"WHERE Z_ENT IN ({','.join('?' * len(entities))})"
                 if entities is not None else "")
        params = entities or []
        optional = [
            column if column in record_columns else "NULL"
            for column in ("ZFIRSTNAME", "ZLASTNAME", "ZNICKNAME", "ZORGANIZATION",
                           "ZISORGANIZATION")
        ]
        contacts: dict[int, Contact] = {}
        for pk, uid, first, last, nick, org, is_org in conn.execute(
            f"SELECT Z_PK, ZUNIQUEID, {', '.join(optional)}"
            f" FROM ZABCDRECORD {where} ORDER BY Z_PK", params
        ):
            if not uid:
                continue
            organization = bool(is_org) or bool(org and not any((first, last, nick)))
            contacts[pk] = Contact(
                uid, _clean_name(first, last, nick, org),
                "organization" if organization else "person", {Path(path).name},
            )

        for table, column in (
            ("ZABCDPHONENUMBER", "ZFULLNUMBER"),
            ("ZABCDEMAILADDRESS", "ZADDRESS"),
        ):
            if table not in tables:
                continue
            columns = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            if column not in columns or "ZOWNER" not in columns:
                continue
            label_column = "ZLABEL" if "ZLABEL" in columns else "NULL"
            for owner, value, label in conn.execute(
                f"SELECT ZOWNER, {column}, {label_column} FROM {table}"
            ):
                contact = contacts.get(owner)
                if contact is not None and value:
                    contact.add(normalize(value, region), value, label)

        table = "ZABCDMESSAGINGADDRESS"
        if table in tables:
            columns = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            if {"ZOWNER", "ZADDRESS"} <= columns:
                label_column = "ZLABEL" if "ZLABEL" in columns else "NULL"
                service_column = next(
                    (column for column in ("ZSERVICE", "ZSERVICENAME", "ZPROTOCOL")
                     if column in columns),
                    None,
                ) or "NULL"
                for owner, value, label, service in conn.execute(
                    f"SELECT ZOWNER, ZADDRESS, {label_column}, {service_column} FROM {table}"
                ):
                    contact = contacts.get(owner)
                    if contact is not None and value:
                        contact.add(_messaging_identity(value, service, region), value, label)
        return list(contacts.values())
    finally:
        conn.close()


def load_contacts(conn: sqlite3.Connection, paths, region: str | None = None, *,
                  manage_transaction: bool = True) -> dict:
    """Rebuild the contacts tables from the snapshot's Contacts databases."""
    merged: dict[str, Contact] = {}
    counts: Counter = Counter()
    for path in paths:
        records = read_db(path, region)
        counts["databases_read"] += 1
        counts["records"] += len(records)
        for record in records:
            existing = merged.get(record.uid)
            if existing is None:
                merged[record.uid] = record
                continue
            counts["duplicates_merged"] += 1
            existing.sources |= record.sources
            existing.name = existing.name or record.name
            if record.kind == "organization":
                existing.kind = "organization"
            for identity, raw, label in record.handles.values():
                existing.add(identity, raw, label)

    if manage_transaction:
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
    try:
        drop_downstream(conn, "contacts")
        for stmt in SCHEMA:
            conn.execute(stmt)
        for contact in merged.values():
            cur = conn.execute(
                "INSERT INTO contacts (uid, name, kind, sources) VALUES (?, ?, ?, ?)",
                (contact.uid, contact.name, contact.kind, ",".join(sorted(contact.sources))))
            conn.executemany(
                "INSERT OR IGNORE INTO contact_handles (contact_id, key, kind, raw, label)"
                " VALUES (?, ?, ?, ?, ?)",
                [(cur.lastrowid, identity.key, identity.kind, raw, label)
                 for identity, raw, label in contact.handles.values()])
        report = _report(conn, counts)
        if manage_transaction:
            conn.execute("COMMIT")
    except BaseException:
        if manage_transaction:
            conn.execute("ROLLBACK")
        raise
    return report


def _report(conn: sqlite3.Connection, counts: Counter) -> dict:
    q = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "databases_read": counts.get("databases_read", 0),
        "duplicates_merged": counts.get("duplicates_merged", 0),
        "contacts": q("SELECT count(*) FROM contacts"),
        "named": q("SELECT count(*) FROM contacts WHERE name IS NOT NULL"),
        "organizations": q("SELECT count(*) FROM contacts WHERE kind = 'organization'"),
        "with_handles": q("SELECT count(DISTINCT contact_id) FROM contact_handles"),
        "handles_by_kind": {k: n for k, n in conn.execute(
            "SELECT kind, count(*) FROM contact_handles GROUP BY kind ORDER BY 2 DESC")},
        "unusable_handles": q("SELECT count(*) FROM contact_handles WHERE kind = 'unknown'"),
    }


def format_report(report: dict) -> str:
    kinds = ", ".join(f"{n} {k}" for k, n in report["handles_by_kind"].items()) or "none"
    return (
        f"contacts databases read    {report['databases_read']:>6,}\n"
        f"contacts                   {report['contacts']:>6,}"
        f"   ({report['named']:,} named, {report['with_handles']:,} with a handle,"
        f" {report.get('organizations', 0):,} organizations)\n"
        f"contact handles            {kinds}\n"
        f"unusable contact handles   {report['unusable_handles']:>6,}"
    )
