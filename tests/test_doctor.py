# Doctor checks must be honest: a discoverable file is not a readable one.

import json
import os
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "snapshot.sh"


@pytest.fixture
def doctor(tmp_path, monkeypatch):
    # The doctor module pointed at a throwaway home. Patched, not reloaded, which would break
    # identity checks.
    import conscience.doctor as mod

    messages = tmp_path / "Messages"
    book = tmp_path / "AddressBook"
    data = tmp_path / "data"
    messages.mkdir()
    book.mkdir()
    # Env vars for snapshot.sh, which the tests run as a subprocess.
    monkeypatch.setenv("CONSCIENCE_MESSAGES_DIR", str(messages))
    monkeypatch.setenv("CONSCIENCE_ADDRESSBOOK_DIR", str(book))
    monkeypatch.setenv("CONSCIENCE_DATA_DIR", str(data))
    monkeypatch.setattr(mod, "MESSAGES_DIR", messages)
    monkeypatch.setattr(mod, "ADDRESSBOOK_DIR", book)
    monkeypatch.setattr(mod, "DATA_DIR", data)
    monkeypatch.setattr(mod, "SNAPSHOT_DIR", data / "snapshots")
    monkeypatch.setattr(mod, "CHAT_DB", data / "snapshots" / "chat.db")
    monkeypatch.setattr(mod, "CONTACTS_DIR", data / "snapshots" / "contacts")
    monkeypatch.setattr(mod, "MEMORY_DB", data / "memory.db")
    monkeypatch.setattr(mod, "OVERRIDES", data / "overrides.toml")
    return mod


def make_db(path: Path, table: str = "message"):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute(f"CREATE TABLE {table} (x)")
    conn.execute(f"INSERT INTO {table} VALUES (1)")
    conn.commit()
    conn.close()
    return path


def test_messages_check_fails_when_unreadable(doctor, tmp_path):
    db = make_db(Path(os.environ["CONSCIENCE_MESSAGES_DIR"]) / "chat.db")
    assert doctor.check_messages_access("App").ok
    db.chmod(0)
    try:
        check = doctor.check_messages_access("App")
        assert not check.ok
        assert "Full Disk Access" in check.fix
    finally:
        db.chmod(stat.S_IRUSR | stat.S_IWUSR)


def test_contacts_check_requires_readability_not_existence(doctor):
    # Regression: an unreadable Contacts db used to pass because the path existed.
    book = Path(os.environ["CONSCIENCE_ADDRESSBOOK_DIR"])
    assert not doctor.check_contacts_access().ok  # none present yet

    db = make_db(book / "AddressBook-v22.abcddb", "ZABCDRECORD")
    db.chmod(0)
    try:
        check = doctor.check_contacts_access()
        assert not check.ok, "an unreadable database must not count as readable"
        assert "none readable" in check.detail
    finally:
        db.chmod(stat.S_IRUSR | stat.S_IWUSR)
    assert doctor.check_contacts_access().ok


@pytest.mark.parametrize("folder", ["empty", "missing", "accounts without one"])
def test_no_contacts_database_is_a_warning_not_a_failure(doctor, folder):
    # `start` goes on without one, so `doctor` must not fail on it.
    from io import StringIO

    book = doctor.ADDRESSBOOK_DIR
    if folder == "missing":
        book.rmdir()
    elif folder == "accounts without one":
        (book / "Sources" / "an-account").mkdir(parents=True)
    check, out = doctor.check_contacts_access(), StringIO()
    assert not check.ok and check.advisory
    assert doctor.report([check], stream=out) is True
    assert "warn  Contacts databases readable" in out.getvalue()
    assert "open the Contacts app once" in out.getvalue()


@pytest.mark.parametrize("locked", ["database", "folder", "accounts", "one account"])
def test_contacts_that_are_there_but_locked_are_still_a_failure(doctor, locked):
    book = doctor.ADDRESSBOOK_DIR
    account = book / "Sources" / "an-account"
    where = account if locked in ("accounts", "one account") else book
    db = make_db(where / "AddressBook-v22.abcddb", "ZABCDRECORD")
    path = {"database": db, "folder": book, "accounts": book / "Sources", "one account": account}[locked]
    mode = path.stat().st_mode
    path.chmod(0)
    try:
        check = doctor.check_contacts_access()
    finally:
        path.chmod(mode)
    assert not check.ok and not check.advisory
    assert "Full Disk Access" in check.fix


def test_contacts_check_finds_per_account_databases(doctor):
    book = Path(os.environ["CONSCIENCE_ADDRESSBOOK_DIR"])
    make_db(book / "Sources" / "UUID-1" / "AddressBook-v22.abcddb", "ZABCDRECORD")
    make_db(book / "Sources" / "UUID-2" / "AddressBook-v22.abcddb", "ZABCDRECORD")
    check = doctor.check_contacts_access()
    assert check.ok and "2 of 2" in check.detail


def test_snapshot_checks_before_and_after_running_snapshot(doctor, tmp_path):
    messages = Path(os.environ["CONSCIENCE_MESSAGES_DIR"])
    make_db(messages / "chat.db")
    assert not doctor.check_snapshot().ok
    assert not doctor.check_snapshot_readonly().ok

    env = {**os.environ, "CONSCIENCE_ADDRESSBOOK_DIR": str(tmp_path / "none")}
    assert subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True).returncode == 0

    assert doctor.check_snapshot().ok
    assert doctor.check_snapshot_readonly().ok
    assert doctor.check_snapshot_fresh().ok


def test_snapshot_flagged_stale_when_live_data_is_newer(doctor):
    messages = Path(os.environ["CONSCIENCE_MESSAGES_DIR"])
    make_db(messages / "chat.db")
    manifest = doctor.SNAPSHOT_DIR / "manifest.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({
        "created_at": "2000-01-01T00:00:00Z",
        "chat_db": {"message_rows": 1},
    }))
    check = doctor.check_snapshot_fresh()
    assert not check.ok and "newer" in check.detail


def test_corrupt_manifest_is_reported(doctor):
    manifest = doctor.SNAPSHOT_DIR / "manifest.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{not json")
    check = doctor.check_snapshot()
    assert not check.ok and "unreadable" in check.detail


def test_netguard_check_passes_under_the_guard(doctor):
    assert doctor.check_netguard().ok  # conftest installs the guard


def test_netguard_check_fails_when_not_installed(doctor):
    from conscience import netguard
    netguard.uninstall()
    try:
        assert not doctor.check_netguard().ok
    finally:
        netguard.install()


def test_responsible_app_walks_to_an_app_bundle(doctor):
    assert isinstance(doctor.responsible_app(), str)
    assert doctor.responsible_app(pid=1) in ("your terminal app", "Visual Studio Code")


def test_advisory_failure_does_not_fail_the_report(doctor, capsys):
    # A stale snapshot is a warning: Messages touches chat.db constantly.
    checks = [doctor.Check("fresh", False, "live data is newer", "re-snapshot", advisory=True)]
    assert doctor.report(checks) is True
    out = capsys.readouterr().out
    assert "warn  fresh" in out and "re-snapshot" in out
    assert "All required checks passed" in out


def test_stale_snapshot_check_is_advisory(doctor, tmp_path):
    live = make_db(Path(os.environ["CONSCIENCE_MESSAGES_DIR"]) / "chat.db")
    env = {**os.environ, "CONSCIENCE_ADDRESSBOOK_DIR": str(tmp_path / "none")}
    assert subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True).returncode == 0
    os.utime(live, (live.stat().st_atime + 120, live.stat().st_mtime + 120))
    stale = doctor.check_snapshot_fresh()
    assert not stale.ok and stale.advisory
    # A missing snapshot is a real blocker, not a warning.
    assert not doctor.check_snapshot().advisory


def test_report_exit_status_and_output(doctor, capsys):
    ok = doctor.report([doctor.Check("a", True, "fine"), doctor.Check("b", False, "bad", "do x")])
    out = capsys.readouterr().out
    assert ok is False
    assert "FAIL  b: bad" in out and "do x" in out
    assert doctor.report([doctor.Check("a", True, "fine")]) is True


def test_main_runs_doctor_under_the_guard():
    result = subprocess.run(
        [sys.executable, "-m", "conscience", "doctor"],
        capture_output=True, text=True,
        cwd=Path(__file__).resolve().parent.parent,
    )
    assert "Network guard active" in result.stdout
    assert "outside blocked" in result.stdout


def test_fresh_snapshot_is_not_reported_stale_immediately(doctor, tmp_path):
    # Regression: second-truncated timestamps made a new snapshot look stale.
    make_db(Path(os.environ["CONSCIENCE_MESSAGES_DIR"]) / "chat.db")
    env = {**os.environ, "CONSCIENCE_ADDRESSBOOK_DIR": str(tmp_path / "none")}
    assert subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True).returncode == 0
    check = doctor.check_snapshot_fresh()
    assert check.ok, check.detail


def test_new_messages_make_snapshot_stale(doctor, tmp_path):
    live = make_db(Path(os.environ["CONSCIENCE_MESSAGES_DIR"]) / "chat.db")
    env = {**os.environ, "CONSCIENCE_ADDRESSBOOK_DIR": str(tmp_path / "none")}
    assert subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True).returncode == 0
    os.utime(live, (live.stat().st_atime + 120, live.stat().st_mtime + 120))
    assert not doctor.check_snapshot_fresh().ok


def test_schema_check_detects_missing_tables(doctor, tmp_path):
    messages = Path(os.environ["CONSCIENCE_MESSAGES_DIR"])
    make_db(messages / "chat.db")  # has a `message` table, but not M1's columns
    env = {**os.environ, "CONSCIENCE_ADDRESSBOOK_DIR": str(tmp_path / "none")}
    assert subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True).returncode == 0
    check = doctor.check_snapshot_schema()
    assert not check.ok
    assert "table handle" in check.detail and "message.attributedBody" in check.detail


def test_schema_check_passes_on_a_realistic_chat_db(doctor, tmp_path):
    # Uses the shared builder, so this cannot drift from what the reader needs.
    from conscience.demo.chatdb import ChatDB

    messages = Path(os.environ["CONSCIENCE_MESSAGES_DIR"])
    (messages / "chat.db").unlink(missing_ok=True)
    ChatDB(messages / "chat.db").done()
    env = {**os.environ, "CONSCIENCE_ADDRESSBOOK_DIR": str(tmp_path / "none")}
    assert subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True).returncode == 0
    assert doctor.check_snapshot_schema().ok


# --- memory.db staleness ---------------------------------------------------------

def ingest_snapshot(doctor_module, tmp_path, *, sha="abc123"):
    # Pretend an ingest ran against a snapshot with this checksum.
    doctor_module.MEMORY_DB.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(doctor_module.MEMORY_DB)
    conn.execute("CREATE TABLE IF NOT EXISTS ingest_runs (run_at TEXT, sources TEXT,"
                 " snapshot_sha256 TEXT, report TEXT)")
    conn.execute("INSERT INTO ingest_runs VALUES ('now', 'imessage_mac', ?, '{}')", (sha,))
    conn.commit()
    conn.close()


def sha_of(content: str) -> str:
    import hashlib
    return hashlib.sha256(content.encode()).hexdigest()


def write_manifest(doctor_module, content):
    # A snapshot holding `content`, and its manifest. Returns the sha256.
    doctor_module.SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    doctor_module.CHAT_DB.write_text(content)
    sha = sha_of(content)
    (doctor_module.SNAPSHOT_DIR / "manifest.json").write_text(json.dumps(
        {"created_at": "2026-09-20T00:00:00Z", "chat_db": {"sha256": sha, "message_rows": 1}}))
    return sha


def test_memory_db_missing_is_advisory(doctor):
    check = doctor.check_memory_db_current()
    assert not check.ok and check.advisory and "ingest" in check.fix


def test_memory_db_matching_the_snapshot_passes(doctor, tmp_path):
    sha = write_manifest(doctor, "snapshot one")
    ingest_snapshot(doctor, tmp_path, sha=sha)
    assert doctor.check_memory_db_current().ok


def test_memory_db_built_from_an_older_snapshot_fails(doctor, tmp_path):
    # The silent case: tables exist, queries work, answers are out of date.
    old = sha_of("the old snapshot")
    ingest_snapshot(doctor, tmp_path, sha=old)
    new = write_manifest(doctor, "the new snapshot")
    check = doctor.check_memory_db_current()
    assert not check.ok and not check.advisory, "a stale memory.db must fail, not just warn"
    assert old[:12] in check.detail and new[:12] in check.detail
    assert "ingest" in check.fix


def test_memory_db_without_an_ingest_record_is_advisory(doctor, tmp_path):
    write_manifest(doctor, "snapshot one")
    doctor.MEMORY_DB.parent.mkdir(parents=True, exist_ok=True)
    sqlite3.connect(doctor.MEMORY_DB).execute("CREATE TABLE unrelated (x)").connection.close()
    check = doctor.check_memory_db_current()
    assert not check.ok and check.advisory


def test_stale_memory_db_fails_the_whole_doctor_run(doctor, tmp_path, capsys):
    ingest_snapshot(doctor, tmp_path, sha=sha_of("the old snapshot"))
    write_manifest(doctor, "the new snapshot")
    checks = [c for c in doctor.run_checks() if c.name == "memory.db matches the snapshot"]
    assert len(checks) == 1
    assert doctor.report(checks) is False
