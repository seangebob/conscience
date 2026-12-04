"""Retrieval handoff regressions for failed inference and non-finite vectors."""

import sqlite3

import numpy as np

from conscience import db
from conscience.__main__ import main
from conscience.retrieve import embed, verify
from conscience.retrieve.select import build_selections
from tests.fixtures.fake_embedder import FakeEmbedder
from tests.fixtures.story import FAKE, story


class FailingEmbedder(FakeEmbedder):
    model_id = "fixture-new-embedder"

    def encode(self, texts, **kwargs):
        raise OSError("simulated inference failure")


def test_failed_inference_preserves_existing_selections(story, tmp_path, monkeypatch):
    build_selections(story, model_id=FAKE)
    before = story.execute("SELECT * FROM selections ORDER BY 1, 2, 3").fetchall()
    assert before
    monkeypatch.setattr(db, "MEMORY_DB", tmp_path / "memory.db")
    monkeypatch.setattr(embed, "Embedder", FailingEmbedder)

    assert main(["retrieve"]) != 0

    after = story.execute("SELECT * FROM selections ORDER BY 1, 2, 3").fetchall()
    assert [tuple(row) for row in after] == [tuple(row) for row in before]


def test_nonfinite_vectors_cannot_pass_verification(story):
    vector = embed.to_blob(np.full(FakeEmbedder.dim, np.nan, dtype=np.float32))
    try:
        story.execute("UPDATE embedding_cache SET vector = ? WHERE model = ?", (vector, FAKE))
    except sqlite3.IntegrityError:
        return

    assert not verify.check_every_window_has_a_vector(story, FAKE, FakeEmbedder.dim).ok
