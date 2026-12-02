"""Unread messages remain available across ingestion states and path names."""

from tests.fixtures.memdb import memory_db
from tests.test_unread import ADA, data, named, run


def test_unread_uses_handles_after_ingest_before_resolution(data):
    memory_db(data / "memory.db").close()

    result = run(data, "--no-snapshot")

    assert result.returncode == 0, result.stderr
    assert ADA in result.stdout


def test_unread_can_open_a_resolved_database_under_a_quoted_path(data):
    named(data)
    folder = data.rename(data.with_name("O'Brien data"))

    result = run(folder, "--no-snapshot")

    assert result.returncode == 0, result.stderr
    assert "Ada Lovelace" in result.stdout
