"""The full M2 resolve command replaces all stages atomically."""

import sqlite3

import pytest

import memgraph.db as db_paths
import memgraph.resolve.suggest as suggest_step
from memgraph.__main__ import cmd_resolve, main
from memgraph.db import open_memory
from memgraph.ingest.pipeline import ingest
from memgraph.resolve.overrides import OverridesError
from tests.test_sources import FakeSource

M2_TABLES = (
    "handle_keys", "contacts", "contact_handles", "persons", "person_handles",
    "merge_suggestions",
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
    assert "python -m memgraph resolve" in captured.err
    assert "python -m memgraph ingest" not in captured.err


def test_people_with_stale_m2_schema_points_to_resolve(tmp_path, monkeypatch, capsys):
    """A stale M2 schema means ingest has run and resolve is out of date.
    The test sets that state up rather than assuming it — it once passed only
    because the owner's real memory.db supplied the ingested messages."""
    import memgraph.__main__ as cli

    configure(tmp_path, monkeypatch)

    def stale_schema(_n):
        raise sqlite3.OperationalError("no such column: contacts.kind")

    monkeypatch.setattr(cli, "cmd_people", stale_schema)
    assert main(["people"]) == 1
    captured = capsys.readouterr()
    assert "python -m memgraph resolve" in captured.err
