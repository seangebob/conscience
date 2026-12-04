"""M5.1: the embedding model — pinned, verified, offline, and faithful to the reference.

Tests marked with the `pinned_model` fixture need the real model files, fetched
by scripts/fetch_model.py. Locally they are skipped when it has not been run;
CI sets CONSCIENCE_REQUIRE_MODEL, so there a missing model fails instead of
quietly skipping the only check that the vectors are right.
"""

import importlib.util
import json
import os
from pathlib import Path

import numpy as np
import pytest

from conscience import netguard
from conscience.retrieve import model
from conscience.retrieve.wordpiece import normalize, pre_tokenize

REFERENCE = json.loads((Path(__file__).parent / "fixtures" / "minilm_reference.json")
                       .read_text(encoding="utf-8"))
FETCH_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "fetch_model.py"


@pytest.fixture
def pinned_model() -> Path:
    found = model.problems()
    if found:
        message = f"embedding model not fetched ({'; '.join(found)}): run {model.FETCH}"
        if os.environ.get("CONSCIENCE_REQUIRE_MODEL"):
            pytest.fail(message)
        pytest.skip(message)
    return model.model_path()


# -- the pin -----------------------------------------------------------------

def test_the_reference_was_made_from_the_pinned_revision():
    assert REFERENCE["repo"] == model.REPO
    assert REFERENCE["revision"] == model.REVISION
    assert REFERENCE["max_seq_length"] == model.MAX_TOKENS


def test_cache_key_names_the_model_and_its_revision():
    assert model.REPO in model.MODEL_ID
    assert model.REVISION[:12] in model.MODEL_ID


def test_missing_model_is_reported_with_the_fix(tmp_path, monkeypatch):
    monkeypatch.setattr(model, "MODEL_DIR", tmp_path)
    assert model.problems() == ["model.onnx is missing", "vocab.txt is missing"]
    with pytest.raises(model.ModelMissing, match="fetch_model.py"):
        model.require()


def _fake_files(tmp_path, monkeypatch, content: dict[str, bytes]):
    """A pin whose files are small, so a test can write them."""
    import hashlib

    monkeypatch.setattr(model, "MODEL_DIR", tmp_path)
    monkeypatch.setattr(model, "FILES", {
        name: (len(data), hashlib.sha256(data).hexdigest()) for name, data in content.items()})
    model.model_path().mkdir(parents=True, exist_ok=True)


def test_a_file_of_the_right_size_but_different_content_is_refused(tmp_path, monkeypatch):
    _fake_files(tmp_path, monkeypatch, {"onnx/model.onnx": b"weights", "vocab.txt": b"a\nb\n"})
    model.local("onnx/model.onnx").write_bytes(b"WEIGHTS")     # same length, other bytes
    model.local("vocab.txt").write_bytes(b"a\nb\n")
    assert model.problems() == ["model.onnx does not match its pinned hash"]
    with pytest.raises(model.ModelMissing):
        model.require()


def test_a_truncated_file_is_refused_before_hashing(tmp_path, monkeypatch):
    _fake_files(tmp_path, monkeypatch, {"onnx/model.onnx": b"weights", "vocab.txt": b"a\nb\n"})
    model.local("onnx/model.onnx").write_bytes(b"weig")
    model.local("vocab.txt").write_bytes(b"a\nb\n")
    assert model.problems() == ["model.onnx is 4 bytes, not 7"]


def test_embedder_refuses_an_unverified_model(tmp_path, monkeypatch):
    from conscience.retrieve.embed import Embedder

    monkeypatch.setattr(model, "MODEL_DIR", tmp_path)
    with pytest.raises(model.ModelMissing):
        Embedder()


def test_doctor_warns_without_failing_when_the_model_is_missing(tmp_path, monkeypatch):
    from conscience import doctor

    monkeypatch.setattr(model, "MODEL_DIR", tmp_path)
    check = doctor.check_embedding_model()
    assert not check.ok and check.advisory
    assert "fetch_model.py" in check.fix


def test_doctor_passes_a_verified_model(tmp_path, monkeypatch):
    from conscience import doctor

    _fake_files(tmp_path, monkeypatch, {"onnx/model.onnx": b"weights", "vocab.txt": b"a\n"})
    model.local("onnx/model.onnx").write_bytes(b"weights")
    model.local("vocab.txt").write_bytes(b"a\n")
    assert doctor.check_embedding_model().ok


# -- the fetch script, driven through file:// so no test touches the network --

@pytest.fixture
def fetch(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("fetch_model", FETCH_SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    served = tmp_path / "served"
    served.mkdir()
    monkeypatch.setattr(mod, "url", lambda name: (served / Path(name).name).as_uri())
    _fake_files(tmp_path / "models", monkeypatch, {"onnx/model.onnx": b"weights"})
    return mod, served


def test_fetch_installs_a_verified_file_read_only(fetch):
    mod, served = fetch
    (served / "model.onnx").write_bytes(b"weights")
    size, sha = model.FILES["onnx/model.onnx"]
    assert mod.fetch("onnx/model.onnx", size, sha).startswith("downloaded")
    installed = model.local("onnx/model.onnx")
    assert installed.read_bytes() == b"weights"
    assert not os.access(installed, os.W_OK)
    assert mod.fetch("onnx/model.onnx", size, sha) == "already present, verified"


def test_fetch_refuses_a_download_that_does_not_match_and_installs_nothing(fetch):
    mod, served = fetch
    (served / "model.onnx").write_bytes(b"tampered")
    size, sha = model.FILES["onnx/model.onnx"]
    with pytest.raises(SystemExit, match="do not match"):
        mod.fetch("onnx/model.onnx", size, sha)
    assert not model.local("onnx/model.onnx").exists()
    assert not list(model.model_path().glob("*.part"))


def test_fetch_replaces_a_corrupt_local_copy(fetch):
    mod, served = fetch
    (served / "model.onnx").write_bytes(b"weights")
    installed = model.local("onnx/model.onnx")
    installed.write_bytes(b"corrupt")
    installed.chmod(0o444)
    size, sha = model.FILES["onnx/model.onnx"]
    assert mod.fetch("onnx/model.onnx", size, sha).startswith("downloaded")
    assert installed.read_bytes() == b"weights"


# -- the tokenizer's rules, which need no model ----------------------------------

@pytest.mark.parametrize("text, expected", [
    ("Café NAÏVE", "cafe naive"),                  # accents stripped, then lowercased
    ("tab\there\nline\rcr", "tab here line cr"),   # \t \n \r are whitespace
    ("a\u2028b\u00a0c", "a b c"),                  # so is Unicode's other whitespace
    ("a\x0bb\x85c", "abc"),                        # but control characters are removed,
                                                   # even ones Unicode calls whitespace
    ("zero\u200bwidth", "zerowidth"),              # format characters too
    ("nul\x00\ufffd", "nul"),
    ("東京", " 東  京 "),                            # each CJK character stands alone
    ("İstanbul", "istanbul"),                      # its dot is a combining mark: stripped
    ("ΟΔΟΣ", "οδοσ"),                              # one character at a time: no final ς
])
def test_normalize(text, expected):
    assert normalize(text) == expected


def test_pre_tokenize_isolates_punctuation_including_ascii_symbols():
    assert pre_tokenize("can't stop, $5+tax! «ok»") == [
        "can", "'", "t", "stop", ",", "$", "5", "+", "tax", "!", "«", "ok", "»"]


def test_pre_tokenize_keeps_non_ascii_symbols_inside_a_word():
    # Emoji and currency signs are symbols, not punctuation: they stay attached.
    assert pre_tokenize("lol😂 €5") == ["lol😂", "€5"]


# -- against the reference ------------------------------------------------------

def test_tokenizer_matches_the_reference_token_for_token(pinned_model):
    from conscience.retrieve.wordpiece import WordPiece

    wp = WordPiece(pinned_model / "vocab.txt")
    mismatched = [case["text"][:40] for case in REFERENCE["cases"]
                  if wp.encode(case["text"], model.MAX_TOKENS) != case["ids"]]
    assert mismatched == []


def test_reference_covers_truncation_and_unknown_words():
    """The cases above would prove little if none of them hit the hard paths."""
    ids = [case["ids"] for case in REFERENCE["cases"]]
    assert any(len(i) == model.MAX_TOKENS for i in ids)     # cut at the limit
    assert any(100 in i for i in ids)                       # [UNK]
    assert any(i == [101, 102] for i in ids)                # nothing but specials


def test_embeddings_match_sentence_transformers(pinned_model):
    from conscience.retrieve.embed import Embedder

    assert netguard.is_installed()    # loaded and run with the network blocked
    embedder = Embedder(pinned_model)
    order = sorted(REFERENCE["embeddings"], key=int)
    got = embedder.encode([REFERENCE["cases"][int(i)]["text"] for i in order])
    want = np.array([REFERENCE["embeddings"][i] for i in order], dtype=np.float32)
    assert got.shape == (len(order), model.DIM)
    assert np.allclose(np.linalg.norm(got, axis=1), 1.0, atol=1e-5)
    # The fixture is rounded to 5 decimals; anything wrong in tokenizing,
    # pooling or padding moves a vector by far more than that.
    assert np.abs(got - want).max() < 2e-5


def test_batching_does_not_change_a_vector(pinned_model):
    """Padding a short text to the length of a long one must not move it."""
    from conscience.retrieve.embed import Embedder

    embedder = Embedder(pinned_model)
    texts = ["ok", "we should get dinner next week, how is thursday for you?"]
    alone = np.vstack([embedder.encode([t]) for t in texts])
    together = embedder.encode(texts, batch_size=2)
    assert np.abs(alone - together).max() < 1e-5


# -- telemetry ---------------------------------------------------------------

def test_onnxruntime_is_loaded_with_its_telemetry_off(monkeypatch):
    """The macOS build posts usage events to Microsoft through Apple's
    networking framework, past the network guard: both switches must be set."""
    import onnxruntime as ort

    from conscience.retrieve import embed
    calls = []
    monkeypatch.setattr(ort, "disable_telemetry_events", lambda: calls.append("off"))
    monkeypatch.delenv("ORT_DISABLE_TELEMETRY", raising=False)
    assert embed.onnxruntime() is ort
    assert os.environ["ORT_DISABLE_TELEMETRY"] == "1" and calls == ["off"]


def test_the_embedder_loads_onnxruntime_only_through_the_switch(monkeypatch, pinned_model):
    from conscience.retrieve import embed
    real, calls = embed.onnxruntime, []
    monkeypatch.setattr(embed, "onnxruntime", lambda: calls.append(1) or real())
    embed.Embedder(pinned_model)
    assert calls == [1]


def test_nothing_else_imports_onnxruntime():
    root = Path(__file__).resolve().parents[1]
    found = [str(p.relative_to(root)) for p in (root / "conscience").rglob("*.py")
             if "import onnxruntime" in p.read_text()]
    assert found == ["conscience/retrieve/embed.py"]
