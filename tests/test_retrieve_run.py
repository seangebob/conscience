"""M5 as one step: the last windows and picks stand until new ones are complete,
and no vector that is not finite, of unit length and the right size is kept
or trusted."""

import numpy as np
import pytest

from conscience.retrieve import embed, select, verify
from conscience.retrieve.run import MessagesChanged, retrieve
from tests.fixtures.fake_embedder import FakeEmbedder
from tests.fixtures.story import FAKE, story  # noqa: F401  (story is a fixture)


def tables(conn):
    return {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY 1, 2, 3")]
            for t in ("windows", "selections")}


@pytest.fixture
def picked(story):
    retrieve(story, FakeEmbedder())
    assert tables(story)["selections"]
    return story


def _changed_messages(conn):
    """A message's text changed: the next rebuild needs a text the cache lacks."""
    conn.execute("UPDATE messages SET text = text || ' (edited)' WHERE id ="
                 " (SELECT message_id FROM window_messages LIMIT 1)")


def test_a_repeat_run_embeds_nothing_and_picks_the_same(picked):
    before = tables(picked)
    _, embedded, _ = retrieve(picked, FakeEmbedder())[:3]
    assert embedded["embedded"] == 0 and tables(picked) == before


def test_a_failure_while_picking_keeps_the_last_picks(picked, monkeypatch):
    before = tables(picked)
    _changed_messages(picked)

    def broken(*a, **kw):
        raise RuntimeError("picking failed")
    monkeypatch.setattr(select, "build_selections", broken)
    with pytest.raises(RuntimeError):
        retrieve(picked, FakeEmbedder())
    assert tables(picked) == before


def test_vectors_made_before_a_failure_are_kept_for_the_retry(picked, monkeypatch):
    """A failure part way through embedding keeps every batch already made;
    the next run embeds only the rest."""
    before = tables(picked)
    picked.execute("UPDATE messages SET text = text || ' (edited)'")    # every text is new
    monkeypatch.setattr(embed, "BATCH", 2)

    class FailsLater(FakeEmbedder):
        calls = 0

        def encode(self, texts, **kw):
            FailsLater.calls += 1
            if FailsLater.calls == 3:
                raise OSError("inference failed")
            return super().encode(texts, **kw)
    with pytest.raises(OSError):
        retrieve(picked, FailsLater())
    assert tables(picked) == before                                     # nothing replaced
    _, embedded, _ = retrieve(picked, FakeEmbedder())[:3]
    assert embedded["embedded"] == embedded["needed"] - embedded["reused"]
    assert embedded["reused"] >= 4                                      # the two batches made


@pytest.mark.parametrize("bad", ["nan", "inf", "zero", "short"])
def test_a_model_that_gives_a_bad_vector_keeps_nothing_of_it(picked, bad):
    before = tables(picked)
    _changed_messages(picked)

    class Broken(FakeEmbedder):
        def encode(self, texts, **kw):
            vectors, tokens = super().encode(texts, **kw)
            vectors = vectors.copy()
            if bad == "short":
                vectors = vectors[:, :-1]
            else:
                vectors[0] = {"nan": np.nan, "inf": np.inf, "zero": 0.0}[bad]
            return vectors, tokens
    with pytest.raises(embed.BadVector):
        retrieve(picked, Broken())
    assert tables(picked) == before
    assert all(embed.usable(b, FakeEmbedder.dim) for (b,) in picked.execute(
        "SELECT vector FROM embedding_cache"))


@pytest.mark.parametrize("blob", [
    embed.to_blob(np.full(FakeEmbedder.dim, np.nan, dtype=np.float32)),
    embed.to_blob(np.zeros(FakeEmbedder.dim, dtype=np.float32)),
    embed.to_blob(np.ones(FakeEmbedder.dim - 1, dtype=np.float32) / np.sqrt(FakeEmbedder.dim - 1)),
    b"\x00\x01\x02",                                       # not even whole float32s
])
def test_a_bad_cached_vector_fails_verification_and_is_made_again(picked, blob):
    (h,) = picked.execute("SELECT text_hash FROM windows LIMIT 1").fetchone()
    picked.execute("UPDATE embedding_cache SET vector = ? WHERE model = ? AND text_hash = ?",
                   (blob, FAKE, h))
    assert not verify.check_every_window_has_a_vector(picked, FAKE, FakeEmbedder.dim).ok
    _, embedded, _ = retrieve(picked, FakeEmbedder())[:3]               # the retry path
    assert embedded["embedded"] == 1
    assert verify.check_every_window_has_a_vector(picked, FAKE, FakeEmbedder.dim).ok


def test_messages_changed_while_embedding_keep_the_last_picks(picked, monkeypatch):
    before = tables(picked)
    _changed_messages(picked)
    real = embed.embed_texts

    def then_ingest(conn, embedder, needed):
        made = real(conn, embedder, needed)
        conn.execute("UPDATE messages SET text = text || ' (again)' WHERE id ="
                     " (SELECT message_id FROM window_messages LIMIT 1 OFFSET 1)")
        return made
    monkeypatch.setattr(embed, "embed_texts", then_ingest)
    with pytest.raises(MessagesChanged):
        retrieve(picked, FakeEmbedder())
    assert tables(picked) == before


def test_picks_that_fail_the_checks_are_not_kept(picked, monkeypatch, tmp_path, capsys):
    """The new picks are checked before they replace the last ones: picks that
    fail an invariant are rolled back, and the command says so and exits 1."""
    import conscience.db
    from conscience.__main__ import main

    before = tables(picked)
    _changed_messages(picked)
    real = select.build_selections

    def false_anchor(conn, **kw):
        report = real(conn, **kw)
        conn.execute("UPDATE selections SET anchors = '[\"latest\"]'"
                     " WHERE rank = (SELECT min(rank) FROM selections)")
        return report
    monkeypatch.setattr(select, "build_selections", false_anchor)
    picked.commit()
    monkeypatch.setattr(conscience.db, "MEMORY_DB", tmp_path / "memory.db")
    monkeypatch.setattr(embed, "Embedder", FakeEmbedder)
    assert main(["retrieve"]) == 1
    assert "the last windows and picks are kept" in capsys.readouterr().err.lower()
    assert tables(picked) == before


def test_a_failed_inference_fails_the_command_and_keeps_the_last_picks(picked, monkeypatch,
                                                                     tmp_path):
    import conscience.db
    from conscience.__main__ import main

    before = tables(picked)
    _changed_messages(picked)

    class Failing(FakeEmbedder):
        def encode(self, texts, **kw):
            raise OSError("inference failed")
    picked.commit()
    monkeypatch.setattr(conscience.db, "MEMORY_DB", tmp_path / "memory.db")
    monkeypatch.setattr(embed, "Embedder", Failing)
    assert main(["retrieve"]) == 1
    assert tables(picked) == before


def test_vectors_pruned_by_another_run_are_a_retry_not_a_crash(picked, monkeypatch, tmp_path,
                                                               capsys):
    """Another run (a newer pin) prunes this run's vectors between embedding and
    picking: the command says to run again, and the last picks stand."""
    import conscience.db
    from conscience.__main__ import main

    before = tables(picked)
    _changed_messages(picked)
    real = embed.embed_texts

    def then_pruned(conn, embedder, needed):
        made = real(conn, embedder, needed)
        conn.execute("DELETE FROM embedding_cache WHERE model = ?", (embedder.model_id,))
        return made
    monkeypatch.setattr(embed, "embed_texts", then_pruned)
    picked.commit()
    monkeypatch.setattr(conscience.db, "MEMORY_DB", tmp_path / "memory.db")
    monkeypatch.setattr(embed, "Embedder", FakeEmbedder)
    assert main(["retrieve"]) == 1
    assert "run `conscience retrieve` again" in capsys.readouterr().err
    assert tables(picked) == before
