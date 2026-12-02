"""The visual export must keep its payload in the private data directory."""

import pytest

from memgraph import db
from memgraph.__main__ import main
from memgraph.visual import export


@pytest.mark.parametrize("linked_destination", ["visual", "data.js"])
def test_visual_refuses_a_link_into_synced_storage(tmp_path, monkeypatch, linked_destination):
    data = tmp_path / "data"
    data.mkdir()
    synced = tmp_path / "Library" / "CloudStorage" / "fixture"
    synced.mkdir(parents=True)
    target = synced / "data.js"
    target.write_text("unrelated fixture contents")
    visual = data / "visual"
    if linked_destination == "visual":
        visual.symlink_to(synced, target_is_directory=True)
    else:
        visual.mkdir()
        (visual / "data.js").symlink_to(target)

    monkeypatch.setattr(db, "DATA_DIR", data)
    monkeypatch.setattr(db, "MEMORY_DB", data / "memory.db")
    monkeypatch.setattr(export, "build", lambda _: {
        "weeks": 0, "nodes": [], "edges": [], "fixture": "synthetic private payload",
    })

    status = main(["visual"])

    assert target.read_text() == "unrelated fixture contents"
    assert set(synced.iterdir()) == {target}
    assert status != 0
