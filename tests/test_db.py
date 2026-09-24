import sqlite3

import pytest

from memgraph.db import open_memory, open_snapshot


@pytest.fixture
def snapshot(tmp_path):
    path = tmp_path / "chat.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE message (ROWID INTEGER PRIMARY KEY, text TEXT)")
    conn.execute("INSERT INTO message (text) VALUES ('hi')")
    conn.commit()
    conn.close()
    return path


def test_snapshot_is_readable(snapshot):
    conn = open_snapshot(snapshot)
    assert conn.execute("SELECT text FROM message").fetchone()["text"] == "hi"


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO message (text) VALUES ('x')",
        "UPDATE message SET text = 'x'",
        "DELETE FROM message",
        "CREATE TABLE t (x)",
    ],
)
def test_snapshot_rejects_writes(snapshot, sql):
    conn = open_snapshot(snapshot)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute(sql)
    assert sqlite3.connect(snapshot).execute("SELECT count(*) FROM message").fetchone()[0] == 1


def test_missing_snapshot_explains_fix(tmp_path):
    with pytest.raises(FileNotFoundError, match="snapshot.sh"):
        open_snapshot(tmp_path / "nope.db")


def test_memory_db_is_writable(tmp_path):
    path = tmp_path / "sub" / "memory.db"
    conn = open_memory(path)
    conn.execute("CREATE TABLE t (x)")
    conn.execute("INSERT INTO t VALUES (1)")
    conn.commit()
    assert path.exists()
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1



def test_the_test_suite_cannot_see_the_real_data_directory():
    """conftest points MEMGRAPH_DATA_DIR at a throwaway directory before
    memgraph.db is imported. If that ever stops happening, a test's result can
    silently depend on — or reach into — the owner's real messages."""
    import memgraph.db as db

    assert db.DATA_DIR != db.DEFAULT_DATA_DIR
    assert db.DEFAULT_DATA_DIR not in db.MEMORY_DB.parents
    assert "memgraph-tests-" in str(db.DATA_DIR)
