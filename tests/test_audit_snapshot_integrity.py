"""The snapshot digest must describe the data on disk."""

import sqlite3
from contextlib import closing

from conscience import db, doctor
from conscience.__main__ import main
from conscience.demo.history import build


def test_doctor_detects_snapshot_bytes_changed_without_a_manifest_change(tmp_path, monkeypatch):
    build(tmp_path)
    snapshots = tmp_path / "snapshots"
    chat = snapshots / "chat.db"
    memory = tmp_path / "memory.db"
    monkeypatch.setattr(db, "SNAPSHOT_DIR", snapshots)
    monkeypatch.setattr(db, "CHAT_DB", chat)
    monkeypatch.setattr(db, "MEMORY_DB", memory)
    monkeypatch.setattr(doctor, "SNAPSHOT_DIR", snapshots)
    monkeypatch.setattr(doctor, "CHAT_DB", chat)
    monkeypatch.setattr(doctor, "MEMORY_DB", memory)
    assert main(["ingest"]) == 0
    assert doctor.check_memory_db_current().ok

    with closing(sqlite3.connect(chat)) as edited, edited:
        edited.execute("UPDATE message SET text = 'Changed synthetic snapshot' WHERE ROWID = 1")

    assert not doctor.check_memory_db_current().ok
