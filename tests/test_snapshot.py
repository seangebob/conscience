"""Run scripts/snapshot.sh against synthetic Messages/Contacts directories."""

import json
import os
import sqlite3
import stat
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from conscience.db import open_snapshot

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "snapshot.sh"


def make_wal_db(path: Path, table: str, rows: int, uncheckpointed: int):
    """Create a WAL-mode DB with some rows left only in the -wal file.

    Returns the open connection: closing it would checkpoint the WAL, and the
    point is to mimic a live app holding the database open.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.execute(f"CREATE TABLE {table} (ROWID INTEGER PRIMARY KEY, text TEXT)")
    conn.executemany(f"INSERT INTO {table} (text) VALUES (?)", [("old",)] * rows)
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.executemany(f"INSERT INTO {table} (text) VALUES (?)", [("new",)] * uncheckpointed)
    conn.commit()
    return conn


@pytest.fixture
def sources(tmp_path):
    messages = tmp_path / "Messages"
    book = tmp_path / "AddressBook"
    conns = [
        make_wal_db(messages / "chat.db", "message", rows=5, uncheckpointed=3),
        make_wal_db(book / "AddressBook-v22.abcddb", "ZABCDRECORD", 2, 0),
        make_wal_db(book / "Sources" / "AAAA-1111" / "AddressBook-v22.abcddb", "ZABCDRECORD", 4, 1),
    ]
    assert (messages / "chat.db-wal").stat().st_size > 0, "fixture should leave rows in the WAL"
    yield messages, book, tmp_path / "data"
    for c in conns:
        c.close()


def run(messages, book, data, **extra):
    env = {
        **os.environ,
        "CONSCIENCE_MESSAGES_DIR": str(messages),
        "CONSCIENCE_ADDRESSBOOK_DIR": str(book),
        "CONSCIENCE_DATA_DIR": str(data),
        **extra,
    }
    return subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True)


def test_snapshot_captures_wal_rows(sources):
    messages, book, data = sources
    result = run(messages, book, data)
    assert result.returncode == 0, result.stderr

    snap = data / "snapshots"
    # 5 checkpointed + 3 only in the WAL: all 8 must be present.
    assert open_snapshot(snap / "chat.db").execute("SELECT count(*) FROM message").fetchone()[0] == 8
    assert not (snap / "chat.db-wal").exists(), "snapshot should be a single self-contained file"

    contacts = sorted(p.name for p in (snap / "contacts").iterdir())
    assert contacts == ["AAAA-1111.abcddb", "main.abcddb"]
    n = open_snapshot(snap / "contacts" / "AAAA-1111.abcddb").execute(
        "SELECT count(*) FROM ZABCDRECORD").fetchone()[0]
    assert n == 5


def test_manifest(sources):
    messages, book, data = sources
    assert run(messages, book, data).returncode == 0
    manifest = json.loads((data / "snapshots" / "manifest.json").read_text())
    assert manifest["chat_db"]["message_rows"] == 8
    assert manifest["contacts_dbs"] == 2
    assert len(manifest["chat_db"]["sha256"]) == 64
    assert manifest["chat_db"]["source_mtime"].endswith("Z")


def test_snapshot_files_are_read_only(sources):
    messages, book, data = sources
    assert run(messages, book, data).returncode == 0
    snap = data / "snapshots"
    for f in [snap / "chat.db", snap / "manifest.json", *(snap / "contacts").iterdir()]:
        assert not os.access(f, os.W_OK), f"{f} should be read-only"
    with pytest.raises(PermissionError):
        (snap / "chat.db").write_bytes(b"oops")


def test_installed_snapshot_is_private_including_a_previously_public_data_dir(sources):
    messages, book, data = sources
    data.mkdir(mode=0o755)
    previous = os.umask(0)
    try:
        result = run(messages, book, data)
    finally:
        os.umask(previous)
    assert result.returncode == 0, result.stderr
    assert stat.S_IMODE(data.stat().st_mode) == 0o700
    for file in (data / "snapshots").rglob("*"):
        assert stat.S_IMODE(file.stat().st_mode) & 0o077 == 0
        if file.is_file():
            assert stat.S_IMODE(file.stat().st_mode) == 0o400


def test_rerun_is_idempotent_and_picks_up_new_messages(sources):
    messages, book, data = sources
    assert run(messages, book, data).returncode == 0
    conn = sqlite3.connect(messages / "chat.db")
    conn.execute("INSERT INTO message (text) VALUES ('newer')")
    conn.commit()
    conn.close()

    result = run(messages, book, data)
    assert result.returncode == 0, result.stderr
    snap = data / "snapshots"
    assert open_snapshot(snap / "chat.db").execute("SELECT count(*) FROM message").fetchone()[0] == 9
    assert json.loads((snap / "manifest.json").read_text())["chat_db"]["message_rows"] == 9
    leftovers = [p for p in data.iterdir() if p.name.startswith(".snapshot.")]
    assert leftovers == [], "staging dirs should be cleaned up"


def test_source_is_untouched(sources):
    messages, book, data = sources
    before = sqlite3.connect(messages / "chat.db").execute("SELECT count(*) FROM message").fetchone()[0]
    assert run(messages, book, data).returncode == 0
    after = sqlite3.connect(messages / "chat.db").execute("SELECT count(*) FROM message").fetchone()[0]
    assert before == after == 8


def test_unreadable_source_explains_full_disk_access(tmp_path):
    result = run(tmp_path / "missing", tmp_path / "book", tmp_path / "data")
    assert result.returncode != 0
    assert "Full Disk Access" in result.stderr
    assert not (tmp_path / "data" / "snapshots").exists()


def test_missing_contacts_warns_but_succeeds(sources, tmp_path):
    messages, _, data = sources
    result = run(messages, tmp_path / "no-book", data)
    assert result.returncode == 0, result.stderr
    assert "no Contacts" in result.stderr


def test_awkward_paths(sources, tmp_path):
    """Quotes and spaces in paths must not break the sqlite dot-command or the JSON."""
    messages, book, _ = sources
    weird = tmp_path / "Sean's \"odd\" dir"
    moved = weird / "Messages"
    moved.parent.mkdir()
    messages.rename(moved)
    data = weird / "data"
    result = run(moved, book, data)
    assert result.returncode == 0, result.stderr
    manifest = json.loads((data / "snapshots" / "manifest.json").read_text())
    assert manifest["chat_db"]["source"] == str(moved / "chat.db")


def test_manifest_uses_timestamp_from_successful_retry(sources, tmp_path):
    """A changed first attempt must not leave a fresh snapshot looking stale."""
    messages, book, data = sources
    wrapper_dir = tmp_path / "bin"
    wrapper_dir.mkdir()
    wrapper = wrapper_dir / "cp"
    wrapper.write_text("""#!/usr/bin/env bash
/bin/cp "$@"
if [[ "$1" == "$AUDIT_TOUCH_TARGET" && ! -e "$AUDIT_TOUCH_FLAG" ]]; then
  /usr/bin/touch "$AUDIT_TOUCH_FLAG"
  /usr/bin/touch -t 203001010101 "$AUDIT_TOUCH_TARGET"
fi
""")
    wrapper.chmod(0o755)
    result = run(
        messages,
        book,
        data,
        PATH=f"{wrapper_dir}:{os.environ['PATH']}",
        AUDIT_TOUCH_TARGET=str(messages / "chat.db"),
        AUDIT_TOUCH_FLAG=str(tmp_path / "touched"),
    )
    assert result.returncode == 0, result.stderr
    manifest = json.loads((data / "snapshots" / "manifest.json").read_text())
    expected = datetime.fromtimestamp(
        int((messages / "chat.db").stat().st_mtime), timezone.utc
    ).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert manifest["chat_db"]["source_mtime"] == expected


def test_source_that_keeps_changing_is_refused(sources, tmp_path):
    """If the app writes during every copy attempt, fail instead of snapshotting a torn pair.

    A cp wrapper touches the source right after each copy, so every attempt is
    guaranteed to see a changed file — timing-independent, unlike a background
    writer thread, which races the copy and passes on fast machines.
    """
    messages, book, data = sources
    wrapper_dir = tmp_path / "bin"
    wrapper_dir.mkdir()
    wrapper = wrapper_dir / "cp"
    wrapper.write_text(
        "#!/usr/bin/env bash\n"
        '/bin/cp "$@"\n'
        'if [[ "$1" == "$AUDIT_TOUCH_TARGET" ]]; then /usr/bin/touch "$AUDIT_TOUCH_TARGET"; fi\n'
    )
    wrapper.chmod(0o755)
    result = run(
        messages, book, data,
        PATH=f"{wrapper_dir}:{os.environ['PATH']}",
        AUDIT_TOUCH_TARGET=str(messages / "chat.db"),
    )
    assert result.returncode != 0
    assert "kept changing" in result.stderr
    assert not (data / "snapshots").exists()


def test_failed_run_keeps_previous_snapshot(sources, tmp_path):
    messages, book, data = sources
    assert run(messages, book, data).returncode == 0
    before = (data / "snapshots" / "manifest.json").read_text()
    # Point at an unreadable source: the run fails, the old snapshot must survive.
    assert run(tmp_path / "gone", book, data).returncode != 0
    assert (data / "snapshots" / "manifest.json").read_text() == before


def _tree(root: Path) -> dict:
    """Every path under root: its permissions, and a file's bytes."""
    import stat as st
    return {str(p.relative_to(root)): (st.S_IMODE(p.stat().st_mode),
                                       p.read_bytes() if p.is_file() else None)
            for p in sorted([root, *root.rglob("*")])}


def _failing_install(tmp_path, how: str) -> dict:
    """A stand-in mv that fails, or kills the script, when the new snapshot is
    being moved into place; every other mv is the real one."""
    import shutil
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    real = shutil.which("mv")
    act = "exit 1" if how == "fails" else 'kill -TERM "$PPID"; sleep 1; exit 1'
    (bin_ / "mv").write_text(f"""#!/bin/sh
case "$1" in */out) {act} ;; esac
exec "{real}" "$@"
""")
    (bin_ / "mv").chmod(0o700)
    return {"PATH": f"{bin_}:{os.environ['PATH']}"}


@pytest.mark.parametrize("how", ["fails", "killed"])
def test_a_failed_install_puts_back_the_last_snapshot_as_it_was(sources, tmp_path, how):
    """The new snapshot cannot be moved into place (or the script is stopped
    just then): the last one is put back, every file and folder with the
    permissions it had, not left writable."""
    messages, book, data = sources
    assert run(messages, book, data).returncode == 0
    before = _tree(data / "snapshots")
    assert run(messages, book, data, **_failing_install(tmp_path, how)).returncode != 0
    assert _tree(data / "snapshots") == before
    assert not list(data.glob(".snapshot.*"))                # nothing left behind
