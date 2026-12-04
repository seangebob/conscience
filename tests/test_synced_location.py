"""Personal data must never be written into a cloud-synced folder."""

import os
import sqlite3
import subprocess
from pathlib import Path

import pytest

from conscience.db import SYNC_MARKER, SyncedLocationError, open_memory, synced_location

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "snapshot.sh"


@pytest.fixture
def synced_dir(tmp_path):
    """A folder carrying the File Provider marker, as iCloud Drive sets it."""
    d = tmp_path / "Documents"
    d.mkdir()
    marked = subprocess.run(["xattr", "-w", SYNC_MARKER, "com.apple.CloudDocs.iCloudDriveFileProvider/X",
                             str(d)], capture_output=True, text=True)
    if marked.returncode != 0:
        # Some setups (a sandboxed terminal, a File Provider that guards the
        # marker) refuse to let a test set it. Nothing is wrong with the check
        # then, only with faking a synced folder: say so, rather than error.
        pytest.skip(f"macOS refused to set the File Provider marker: {marked.stderr.strip()}")
    return d


@pytest.fixture
def chat_db(tmp_path):
    messages = tmp_path / "Messages"
    messages.mkdir()
    conn = sqlite3.connect(messages / "chat.db")
    conn.execute("CREATE TABLE message (x)")
    conn.commit()
    conn.close()
    return messages


def run_snapshot(messages, data_dir, tmp_path):
    env = {**os.environ,
           "CONSCIENCE_MESSAGES_DIR": str(messages),
           "CONSCIENCE_ADDRESSBOOK_DIR": str(tmp_path / "none"),
           "CONSCIENCE_DATA_DIR": str(data_dir)}
    return subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True)


def test_local_dir_is_not_synced(tmp_path):
    assert synced_location(tmp_path) is None
    assert synced_location(tmp_path / "does" / "not" / "exist") is None


def test_marked_folder_and_its_descendants_are_synced(synced_dir):
    assert "iCloudDriveFileProvider" in synced_location(synced_dir)
    assert synced_location(synced_dir / "projects" / "conscience" / "data") is not None


@pytest.mark.parametrize("part", ["Library/Mobile Documents", "Library/CloudStorage"])
def test_known_sync_roots_are_synced(tmp_path, part):
    assert synced_location(tmp_path / part / "Dropbox" / "data") is not None


def test_symlink_into_synced_folder_is_caught(tmp_path, synced_dir):
    link = tmp_path / "innocent-looking"
    link.symlink_to(synced_dir)
    assert synced_location(link / "data") is not None


def test_open_memory_refuses_synced_folder(synced_dir):
    target = synced_dir / "data" / "memory.db"
    with pytest.raises(SyncedLocationError, match="cloud-synced"):
        open_memory(target)
    assert not target.parent.exists(), "nothing should be created before refusing"


@pytest.mark.parametrize("existing", [False, True])
def test_database_filename_symlink_cannot_bypass_sync_check(tmp_path, synced_dir, existing):
    target = synced_dir / "actual.db"
    if existing:
        with sqlite3.connect(target) as conn:
            conn.execute("CREATE TABLE original (x)")
    link = tmp_path / "memory.db"
    link.symlink_to(target)
    before = target.read_bytes() if existing else None
    with pytest.raises(SyncedLocationError, match="cloud-synced"):
        open_memory(link)
    assert (target.read_bytes() if target.exists() else None) == before


def test_doctor_checks_the_database_symlink_target(tmp_path, synced_dir, monkeypatch):
    from conscience import doctor

    link = tmp_path / "memory.db"
    link.symlink_to(synced_dir / "actual.db")
    monkeypatch.setattr(doctor, "DATA_DIR", tmp_path)
    monkeypatch.setattr(doctor, "MEMORY_DB", link)
    assert not doctor.check_data_dir_local().ok


def test_snapshot_refuses_synced_folder(tmp_path, synced_dir, chat_db):
    data = synced_dir / "data"
    result = run_snapshot(chat_db, data, tmp_path)
    assert result.returncode != 0
    assert "cloud-synced" in result.stderr
    assert not data.exists(), "no personal data may be written before refusing"


def test_snapshot_refuses_symlink_into_synced_folder(tmp_path, synced_dir, chat_db):
    link = tmp_path / "local-looking"
    link.symlink_to(synced_dir)
    result = run_snapshot(chat_db, link / "data", tmp_path)
    assert result.returncode != 0 and "cloud-synced" in result.stderr


def test_snapshot_refuses_this_repo_when_it_is_synced(tmp_path, chat_db):
    """The real-world case: the repo lives in an iCloud-synced ~/Documents."""
    repo = Path(__file__).resolve().parent.parent
    if synced_location(repo) is None:
        pytest.skip("this checkout is not in a synced folder")
    data = repo / "data-should-never-exist"
    result = run_snapshot(chat_db, data, tmp_path)
    assert result.returncode != 0 and "cloud-synced" in result.stderr
    assert not data.exists()


def test_snapshot_accepts_local_folder(tmp_path, chat_db):
    result = run_snapshot(chat_db, tmp_path / "local-data", tmp_path)
    assert result.returncode == 0, result.stderr


def test_default_data_dir_is_outside_the_repo():
    from conscience.db import DEFAULT_DATA_DIR
    repo = Path(__file__).resolve().parent.parent
    assert repo not in DEFAULT_DATA_DIR.parents
    assert synced_location(DEFAULT_DATA_DIR) is None
