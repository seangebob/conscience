"""The full M2 resolve command replaces all stages atomically."""

import pytest

import memgraph.db as db_paths
import memgraph.resolve.suggest as suggest_step
from memgraph.__main__ import cmd_resolve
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
