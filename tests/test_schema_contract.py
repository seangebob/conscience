"""The preflight schema check and the reader must require exactly the same things.

A gate that passes a database ingestion then chokes on is worse than no gate,
so every column the reader declares is verified two ways: doctor rejects the
database, and ingestion actually fails on it.
"""

import sqlite3

import pytest

from memgraph import doctor
from memgraph.db import open_memory, open_snapshot
from memgraph.ingest.pipeline import ingest
from memgraph.sources.imessage import (
    REQUIRED_SCHEMA, IMessageSource, STYLE_DIRECT, missing_schema,
)
from tests.fixtures.chatdb import ChatDB, ns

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
