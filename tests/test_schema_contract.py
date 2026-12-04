"""The preflight schema check and the reader must require exactly the same things.

A gate that passes a database ingestion then chokes on is worse than no gate,
so every column the reader declares is verified two ways: doctor rejects the
database, and ingestion actually fails on it.
"""

import sqlite3

import pytest

from conscience import doctor
from conscience.db import open_memory, open_snapshot
from conscience.ingest.pipeline import ingest
from conscience.sources.imessage import (
    REQUIRED_SCHEMA, IMessageSource, STYLE_DIRECT, missing_schema,
)
from conscience.demo.chatdb import ChatDB, ns

T0 = 1_700_000_000

# ROWID is intrinsic to a SQLite table and cannot be dropped, so it is exercised
# by the missing-table cases instead.
DROPPABLE = [(table, column)
             for table, columns in REQUIRED_SCHEMA.items()
             for column in columns if column != "ROWID"]


def build(path):
    db = ChatDB(path)
    db.handle(1, "+16135550123")
    db.chat(1, STYLE_DIRECT, [1])
    db.message(chat=1, date=ns(T0), handle=1, text="hi")
    return db.done()


@pytest.fixture
def chat_db(tmp_path):
    return build(tmp_path / "chat.db")


def test_a_complete_database_satisfies_the_contract(chat_db):
    conn = sqlite3.connect(chat_db)
    assert missing_schema(conn) == []


@pytest.mark.parametrize("table, column", DROPPABLE, ids=lambda v: str(v))
def test_every_required_column_is_both_declared_and_needed(chat_db, tmp_path, table, column):
    conn = sqlite3.connect(chat_db)
    conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    conn.commit()
    conn.close()

    assert missing_schema(sqlite3.connect(chat_db)) == [f"{table}.{column}"]

    with pytest.raises(sqlite3.Error):
        ingest(IMessageSource(open_snapshot(chat_db)), open_memory(tmp_path / "memory.db"))


@pytest.mark.parametrize("table", sorted(REQUIRED_SCHEMA))
def test_every_required_table_is_needed(chat_db, tmp_path, table):
    conn = sqlite3.connect(chat_db)
    conn.execute(f"DROP TABLE {table}")
    conn.commit()
    conn.close()

    assert f"table {table}" in missing_schema(sqlite3.connect(chat_db))

    with pytest.raises(sqlite3.Error):
        ingest(IMessageSource(open_snapshot(chat_db)), open_memory(tmp_path / "memory.db"))


def test_doctor_reports_what_is_missing(chat_db, monkeypatch):
    monkeypatch.setattr(doctor, "CHAT_DB", chat_db)
    assert doctor.check_snapshot_schema().ok

    conn = sqlite3.connect(chat_db)
    conn.execute("ALTER TABLE message DROP COLUMN cache_roomnames")
    conn.commit()
    conn.close()

    check = doctor.check_snapshot_schema()
    assert not check.ok and not check.advisory
    assert "message.cache_roomnames" in check.detail


def test_optional_columns_are_not_required(chat_db, tmp_path):
    """handle.country and the account columns have fallbacks; losing them is fine."""
    conn = sqlite3.connect(chat_db)
    conn.execute("ALTER TABLE handle DROP COLUMN country")
    conn.commit()
    conn.close()

    assert missing_schema(sqlite3.connect(chat_db)) == []
    report = ingest(IMessageSource(open_snapshot(chat_db)), open_memory(tmp_path / "memory.db"))
    assert report["messages"] == 1


# --- the source contract and the database agree, because they are one list ----

import sqlite3 as _sqlite3

from conscience.ingest.pipeline import SCHEMA as _M1_SCHEMA
from conscience.sources.base import CHAT_LINKS, MISS_REASONS, TEXT_SOURCES


def _m1(tmp_path):
    conn = _sqlite3.connect(tmp_path / "contract.db")
    for stmt in _M1_SCHEMA:
        conn.execute(stmt)
    return conn


@pytest.mark.parametrize("reason", MISS_REASONS)
def test_every_miss_reason_the_contract_allows_can_be_stored(tmp_path, reason):
    """A source reporting a reason its own contract lists must not then fail
    ingest on a constraint that kept a separate, older copy of the list."""
    conn = _m1(tmp_path)
    conn.execute("INSERT INTO ingest_misses (source, source_id, reason) VALUES ('s', '1', ?)",
                  (reason,))


def test_a_reason_outside_the_contract_is_refused(tmp_path):
    with pytest.raises(_sqlite3.IntegrityError):
        _m1(tmp_path).execute(
            "INSERT INTO ingest_misses (source, source_id, reason) VALUES ('s', '1', 'made_up')")


@pytest.mark.parametrize("link, text_source", [(l, t) for l in CHAT_LINKS for t in TEXT_SOURCES])
def test_every_link_and_text_source_the_contract_allows_can_be_stored(tmp_path, link, text_source):
    _m1(tmp_path).execute(
        "INSERT INTO messages (source, source_id, chat_kind, chat_link, is_from_me, sender,"
        " ts_unix, ts_utc, text_source, has_attachment)"
        " VALUES ('s', '1', 'direct', ?, 0, '+1', 0, 'x', ?, 0)", (link, text_source))


def test_every_edge_type_the_graph_declares_can_be_stored():
    from conscience.graph.schema import EDGE_TYPES, SCHEMA as GRAPH_SCHEMA

    conn = _sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE persons (id INTEGER PRIMARY KEY)")
    for stmt in GRAPH_SCHEMA:
        conn.execute(stmt)
    conn.executemany("INSERT INTO nodes (id, kind, label) VALUES (?, 'place', ?)",
                     [(1, "a"), (2, "b")])
    for type_ in EDGE_TYPES:
        conn.execute("INSERT INTO edges (source_id, target_id, type, weight, first_ts, last_ts,"
                     " evidence, evidence_count) VALUES (1, 2, ?, 1, 0, 0, '[1]', 1)", (type_,))
