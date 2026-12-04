import os
import sqlite3
import stat

import pytest

from conscience.db import open_memory, open_snapshot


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


def test_personal_database_permissions_are_private_even_with_permissive_umask(tmp_path):
    path = tmp_path / "data" / "memory.db"
    previous = os.umask(0)
    try:
        conn = open_memory(path)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE secret (x)")
        conn.commit()
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
        for file in (path, path.with_name("memory.db-wal"), path.with_name("memory.db-shm")):
            assert stat.S_IMODE(file.stat().st_mode) == 0o600
        conn.close()
    finally:
        os.umask(previous)


def test_existing_data_permissions_are_hardened_on_open(tmp_path):
    path = tmp_path / "memory.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE secret (x)")
    path.chmod(0o644)
    tmp_path.chmod(0o755)
    open_memory(path).close()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(tmp_path.stat().st_mode) == 0o700


def test_sqlite_sidecar_symlinks_are_refused_without_writing_their_target(tmp_path):
    path = tmp_path / "memory.db"
    target = tmp_path / "other-file"
    target.write_text("untouched")
    path.with_name("memory.db-journal").symlink_to(target)
    with pytest.raises(OSError, match="symlink database sidecar"):
        open_memory(path)
    assert target.read_text() == "untouched"


def test_overrides_template_is_created_private_and_existing_corrections_survive(tmp_path, monkeypatch, capsys):
    import conscience.db as db
    from conscience.__main__ import cmd_suggestions
    from conscience.resolve.suggest import suggest_merges
    from tests.fixtures.memdb import memory_db
    from tests.fixtures.story import resolve

    path = tmp_path / "memory.db"
    corrections = tmp_path / "overrides.toml"
    conn = memory_db(path)
    resolve(conn)
    suggest_merges(conn)
    conn.commit()
    conn.close()
    monkeypatch.setattr(db, "MEMORY_DB", path)
    monkeypatch.setattr(db, "OVERRIDES", corrections)
    previous = os.umask(0)
    try:
        assert cmd_suggestions(True) == 0
        assert stat.S_IMODE(corrections.stat().st_mode) == 0o600
        corrections.write_text("# owner's existing corrections")
        assert cmd_suggestions(True) == 0
        assert corrections.read_text() == "# owner's existing corrections"
    finally:
        os.umask(previous)



def test_the_test_suite_cannot_see_the_real_data_directory():
    """conftest points CONSCIENCE_DATA_DIR at a throwaway directory before
    conscience.db is imported. If that ever stops happening, a test's result can
    silently depend on — or reach into — the owner's real messages."""
    import conscience.db as db

    assert db.DATA_DIR != db.DEFAULT_DATA_DIR
    assert db.DEFAULT_DATA_DIR not in db.MEMORY_DB.parents
    assert "conscience-tests-" in str(db.DATA_DIR)
