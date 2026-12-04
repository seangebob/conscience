"""The full M2 resolve command replaces all stages atomically."""

import sqlite3

import pytest

import conscience.db as db_paths
import conscience.resolve.suggest as suggest_step
from conscience.__main__ import cmd_resolve, main
from conscience.db import open_memory
from conscience.ingest.pipeline import ingest
from conscience.resolve.overrides import OverridesError
from tests.test_sources import FakeSource

M2_TABLES = (
    "handle_keys", "contacts", "contact_handles", "persons", "person_handles",
    "merge_suggestions", "resolution_inputs",
)


def configure(tmp_path, monkeypatch):
    data = tmp_path / "data"
    memory = data / "memory.db"
    monkeypatch.setattr(db_paths, "MEMORY_DB", memory)
    monkeypatch.setattr(db_paths, "CONTACTS_DIR", data / "snapshots" / "contacts")
    monkeypatch.setattr(db_paths, "OVERRIDES", data / "overrides.toml")
    conn = open_memory(memory)
    ingest(FakeSource(), conn)
    conn.close()
    return data, memory


def state(memory):
    conn = open_memory(memory)
    try:
        return {
            table: [tuple(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY 1, 2")]
            for table in M2_TABLES
        }
    finally:
        conn.close()


def test_late_resolve_failure_preserves_previous_complete_state(tmp_path, monkeypatch):
    _, memory = configure(tmp_path, monkeypatch)
    assert cmd_resolve("CA") == 0
    before = state(memory)

    def fail(*args, **kwargs):
        raise RuntimeError("suggestion build failed")

    monkeypatch.setattr(suggest_step, "suggest_merges", fail)
    with pytest.raises(RuntimeError, match="suggestion build failed"):
        cmd_resolve("CA")

    assert state(memory) == before


def test_invalid_overrides_preserve_previous_complete_state(tmp_path, monkeypatch):
    data, memory = configure(tmp_path, monkeypatch)
    assert cmd_resolve("CA") == 0
    before = state(memory)
    (data / "overrides.toml").write_text("[[merge]\nkeys = [")

    with pytest.raises(OverridesError):
        cmd_resolve("CA")

    assert state(memory) == before


def configure_doctor(monkeypatch, data, memory):
    from conscience import doctor

    monkeypatch.setattr(doctor, "MEMORY_DB", memory)
    monkeypatch.setattr(doctor, "CONTACTS_DIR", data / "snapshots/contacts")
    monkeypatch.setattr(doctor, "OVERRIDES", data / "overrides.toml")
    return doctor


@pytest.mark.parametrize("change", ["edit", "add", "remove", "overrides"])
def test_contacts_and_override_changes_make_resolution_stale(tmp_path, monkeypatch, change):
    from conscience.demo.contactsdb import ContactsDB

    data, memory = configure(tmp_path, monkeypatch)
    directory = data / "snapshots/contacts"
    directory.mkdir(parents=True)
    path = directory / "main.abcddb"
    book = ContactsDB(path)
    book.contact("synthetic-uid", first="Ada")
    book.done()
    assert cmd_resolve("CA") == 0
    doctor = configure_doctor(monkeypatch, data, memory)
    assert doctor.check_resolution_current().ok
    if change == "edit":
        with sqlite3.connect(path) as book:
            book.execute("UPDATE ZABCDRECORD SET ZFIRSTNAME = 'Grace'")
    elif change == "add":
        ContactsDB(directory / "second.abcddb").done()
    elif change == "remove":
        path.unlink()
    else:
        (data / "overrides.toml").write_text("# changed owner corrections\n")
    check = doctor.check_resolution_current()
    assert not check.ok and not check.advisory
    assert not doctor.report([check])
    assert cmd_resolve("CA") == 0
    assert doctor.check_resolution_current().ok


def test_resolution_input_change_during_build_rolls_back_all_stages(tmp_path, monkeypatch):
    data, memory = configure(tmp_path, monkeypatch)
    cmd_resolve("CA")
    before = state(memory)
    original = suggest_step.suggest_merges

    def change_inputs(*args, **kwargs):
        result = original(*args, **kwargs)
        (data / "overrides.toml").write_text("# changed mid-run\n")
        return result

    monkeypatch.setattr(suggest_step, "suggest_merges", change_inputs)
    with pytest.raises(OSError, match="changed during resolution"):
        cmd_resolve("CA")
    assert state(memory) == before


def test_reingest_clears_resolution_fingerprints(tmp_path, monkeypatch):
    _, memory = configure(tmp_path, monkeypatch)
    cmd_resolve("CA")
    with open_memory(memory) as conn:
        ingest(FakeSource(), conn)
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='resolution_inputs'").fetchone()


def test_cli_reports_invalid_overrides_without_traceback(tmp_path, monkeypatch, capsys):
    data, memory = configure(tmp_path, monkeypatch)
    assert cmd_resolve("CA") == 0
    before = state(memory)
    capsys.readouterr()
    (data / "overrides.toml").write_text("[[merge]\nkeys = [")

    assert main(["resolve", "--region", "CA"]) == 1

    captured = capsys.readouterr()
    assert "overrides.toml" in captured.err
    assert "Traceback" not in captured.err
    assert state(memory) == before


def test_people_before_resolve_points_to_resolve(tmp_path, monkeypatch, capsys):
    configure(tmp_path, monkeypatch)

    assert main(["people"]) == 1

    captured = capsys.readouterr()
    assert "python -m conscience resolve" in captured.err
    assert "python -m conscience ingest" not in captured.err


def test_people_with_stale_m2_schema_points_to_resolve(tmp_path, monkeypatch, capsys):
    """A stale M2 schema means ingest has run and resolve is out of date.
    The test sets that state up rather than assuming it — it once passed only
    because the owner's real memory.db supplied the ingested messages."""
    import conscience.__main__ as cli

    configure(tmp_path, monkeypatch)

    def stale_schema(_n):
        raise sqlite3.OperationalError("no such column: contacts.kind")

    monkeypatch.setattr(cli, "cmd_people", stale_schema)
    assert main(["people"]) == 1
    captured = capsys.readouterr()
    assert "python -m conscience resolve" in captured.err
