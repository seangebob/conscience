# The pinned embedding model and where it lives. Never downloads. Hashes are checked on every load,
# as a changed file would spoil the cache.

import hashlib
import os
from pathlib import Path

REPO = "sentence-transformers/all-MiniLM-L6-v2"
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
# Path in the repo -> (bytes, sha256).
FILES = {
    "onnx/model.onnx": (
        90_405_214, "6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452"),
    "vocab.txt": (
        231_508, "07eced375cec144d27c900241f3e339478dec958f92fddbc551f295c992038a3"),
}
DIM = 384
MAX_TOKENS = 256     # the model's sentence_bert_config.json: longer input is cut
# Part of every cache key: a vector from any other model or revision is a miss.
MODEL_ID = f"{REPO}@{REVISION[:12]}"

DEFAULT_MODEL_DIR = Path.home() / "Library" / "Caches" / "conscience" / "models"
MODEL_DIR = Path(os.environ.get("CONSCIENCE_MODEL_DIR", DEFAULT_MODEL_DIR))
FETCH = "uv run python scripts/fetch_model.py"


class ModelMissing(RuntimeError):
    pass


def model_path() -> Path:
    return MODEL_DIR / f"{REPO.split('/')[1]}-{REVISION[:12]}"


def local(name: str) -> Path:
    """Where the repo file `name` is kept once fetched."""
    return model_path() / Path(name).name


def url(name: str) -> str:
    return f"https://huggingface.co/{REPO}/resolve/{REVISION}/{name}"


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def problems() -> list[str]:
    """What is wrong with the local copy, if anything. Empty means usable."""
    found = []
    for name, (size, sha) in FILES.items():
        path = local(name)
        if not path.exists():
            found.append(f"{path.name} is missing")
        elif path.stat().st_size != size:
            found.append(f"{path.name} is {path.stat().st_size:,} bytes, not {size:,}")
        elif digest(path) != sha:
            found.append(f"{path.name} does not match its pinned hash")
    return found


def require() -> Path:
    """The verified model folder, or an error that says how to get it."""
    found = problems()
    if found:
        raise ModelMissing(
            f"embedding model not usable ({'; '.join(found)}) in {model_path()}.\n"
            f"          Fetch it once with `{FETCH}` — the one step that downloads.")
    return model_path()
