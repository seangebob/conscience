"""What ingest records, and doctor checks, is the snapshot's bytes: not the
manifest's word for them."""

import sqlite3
from contextlib import closing

import pytest

from conscience import db, doctor
from conscience.__main__ import main
from conscience.demo.history import build


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    """The made-up history's snapshot, with every path pointed at it."""
    build(tmp_path)
    snapshots, memory = tmp_path / "snapshots", tmp_path / "memory.db"
    for module in (db, doctor):
        monkeypatch.setattr(module, "SNAPSHOT_DIR", snapshots)
        monkeypatch.setattr(module, "CHAT_DB", snapshots / "chat.db")
        monkeypatch.setattr(module, "MEMORY_DB", memory)
    return snapshots / "chat.db", memory


def _edit(chat):
    with closing(sqlite3.connect(chat)) as edited, edited:
        edited.execute("UPDATE message SET text = 'changed after it was taken' WHERE ROWID = 1")


def _recorded(memory):
    with closing(sqlite3.connect(memory)) as conn:
        return conn.execute("SELECT snapshot_sha256 FROM ingest_runs"
                            " ORDER BY rowid DESC LIMIT 1").fetchone()[0]


def test_ingest_records_the_bytes_it_read(snapshot):
    chat, memory = snapshot
    assert main(["ingest"]) == 0
    assert _recorded(memory) == db.file_sha256(chat)
    assert doctor.check_memory_db_current().ok


def test_a_snapshot_changed_after_it_was_taken_is_refused(snapshot, capsys):
    chat, memory = snapshot
    _edit(chat)
    assert main(["ingest"]) == 1
    assert "not the one its manifest describes" in capsys.readouterr().err
    assert not memory.exists()                                 # nothing was read or written
    check = doctor.check_memory_db_current()
    assert not check.ok


def test_doctor_says_when_the_snapshot_no_longer_matches_its_manifest(snapshot):
    chat, _ = snapshot
    assert main(["ingest"]) == 0
    _edit(chat)
    check = doctor.check_memory_db_current()
    assert not check.ok and "its manifest says" in check.detail and "snapshot" in check.fix


def test_a_snapshot_replaced_while_being_read_is_recorded_as_no_snapshot(snapshot, monkeypatch,
                                                                         capsys):
    """Replaced mid-read: the hash taken before no longer describes what was
    read, so the run is recorded as of no snapshot, and doctor says so."""
    import conscience.ingest.pipeline as pipeline

    chat, memory = snapshot
    real = pipeline.ingest

    def replaced_meanwhile(*args, **kw):
        report = real(*args, **kw)
        _edit(chat)
        return report
    monkeypatch.setattr(pipeline, "ingest", replaced_meanwhile)
    assert main(["ingest"]) == 1
    assert "changed while it was being read" in capsys.readouterr().err
    assert _recorded(memory) is None
    assert not doctor.check_memory_db_current().ok
