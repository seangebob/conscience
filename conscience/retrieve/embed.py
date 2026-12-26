# M5.1: turn text into vectors on this Mac's CPU. Cached by model and text hash, so only new text is
# embedded.

import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from conscience.retrieve import model, windows
from conscience.retrieve.wordpiece import WordPiece

CACHE_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS embedding_cache (
        model     TEXT NOT NULL,      -- repo@revision: another model's vector is a miss
        text_hash TEXT NOT NULL,      -- sha256 of the window's text, not of any id
        tokens    INTEGER NOT NULL,   -- before the model's cut, to count what it cut
        vector    BLOB NOT NULL,      -- little-endian float32, unit length
        PRIMARY KEY (model, text_hash)
    )""",
    # One row per run: how long a full pass takes, and that a re-run only
    # embeds what changed. Counts and timings only.
    """CREATE TABLE IF NOT EXISTS embedding_runs (
        run_at   TEXT NOT NULL,
        model    TEXT NOT NULL,
        needed   INTEGER NOT NULL,    -- distinct window texts
        embedded INTEGER NOT NULL,    -- computed by this run
        reused   INTEGER NOT NULL,    -- found in the cache
        pruned   INTEGER NOT NULL,    -- cached vectors no window needs any more
        seconds  REAL NOT NULL        -- wall time spent embedding
    )""",
]
BATCH = 256   # committed as it goes: an interrupted run keeps what it finished


def onnxruntime():
    # ONNX Runtime with its telemetry off. Load it only through here: its macOS build reports usage
    # to Microsoft, past the network guard.
    os.environ["ORT_DISABLE_TELEMETRY"] = "1"
    import onnxruntime as ort   # imported late: only the embedder needs it

    ort.disable_telemetry_events()
    return ort


class Embedder:
    # The pinned model, verified and loaded. Tests use a stand-in with `model_id`, `dim` and
    # `encode`.
    model_id = model.MODEL_ID
    dim = model.DIM
    max_tokens = model.MAX_TOKENS

    def __init__(self, path: Path | None = None, *, threads: int = 0):
        ort = onnxruntime()

        path = Path(path) if path is not None else model.require()
        self.tokenizer = WordPiece(path / "vocab.txt")
        options = ort.SessionOptions()
        options.log_severity_level = 3        # errors only
        options.intra_op_num_threads = threads   # 0: one per core
        self.session = ort.InferenceSession(
            str(path / "model.onnx"), options, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.session.get_inputs()}

    def encode(self, texts: list[str], batch_size: int = 32, *, return_tokens: bool = False):
        # One unit-length vector per text, in order, and each text's token count if asked.
        raw = [self.tokenizer.ids(t) for t in texts]
        ids = [self.tokenizer.frame(r, self.max_tokens) for r in raw]
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        # Similar lengths batched together, so little of each batch is padding.
        order = sorted(range(len(ids)), key=lambda i: len(ids[i]))
        for start in range(0, len(order), batch_size):
            batch = order[start:start + batch_size]
            out[batch] = self._run([ids[i] for i in batch])
        return (out, [len(r) + 2 for r in raw]) if return_tokens else out

    def _run(self, batch: list[list[int]]) -> np.ndarray:
        width = max(len(ids) for ids in batch)
        input_ids = np.zeros((len(batch), width), dtype=np.int64)
        mask = np.zeros((len(batch), width), dtype=np.int64)
        for row, ids in enumerate(batch):
            input_ids[row, :len(ids)] = ids
            mask[row, :len(ids)] = 1
        feed = {"input_ids": input_ids, "attention_mask": mask}
        if "token_type_ids" in self.inputs:
            feed["token_type_ids"] = np.zeros_like(input_ids)
        tokens = self.session.run(None, feed)[0]           # (batch, width, dim)
        weights = mask[:, :, None].astype(np.float32)
        mean = (tokens * weights).sum(axis=1) / np.maximum(weights.sum(axis=1), 1e-9)
        return mean / np.maximum(np.linalg.norm(mean, axis=1, keepdims=True), 1e-12)


def to_blob(vector: np.ndarray) -> bytes:
    return np.asarray(vector, dtype="<f4").tobytes()


def from_blob(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype="<f4")


def usable(blob: bytes, dim: int) -> bool:
    # A cached vector that can be trusted. Finiteness is checked first, because NaN passes a test of
    # length alone.
    if not isinstance(blob, bytes) or len(blob) != dim * 4:
        return False
    v = from_blob(blob)
    return bool(np.isfinite(v).all()) and abs(float(np.linalg.norm(v)) - 1.0) <= 1e-3


class BadVector(ValueError):
    pass


def embed_texts(conn: sqlite3.Connection, embedder, needed: dict[str, str]) -> dict:
    # Embed every text in `needed` with no usable vector. Each batch commits, so a failure keeps the
    # ones made.
    conn.isolation_level = None
    for stmt in CACHE_SCHEMA:
        conn.execute(stmt)
    have = {h for h, blob in conn.execute(
        "SELECT text_hash, vector FROM embedding_cache WHERE model = ?", (embedder.model_id,))
        if usable(blob, embedder.dim)}
    missing = sorted(h for h in needed if h not in have)
    started = time.perf_counter()
    for start in range(0, len(missing), BATCH):
        chunk = missing[start:start + BATCH]
        vectors, tokens = embedder.encode([needed[h] for h in chunk], return_tokens=True)
        blobs = [to_blob(v) for v in vectors]
        if len(blobs) != len(chunk) or not all(usable(b, embedder.dim) for b in blobs):
            raise BadVector(f"{embedder.model_id} gave a vector that is not {embedder.dim}"
                            " finite numbers of unit length: none of this batch was kept")
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.executemany(
                "INSERT OR REPLACE INTO embedding_cache (model, text_hash, tokens, vector)"
                " VALUES (?, ?, ?, ?)",
                [(embedder.model_id, h, n, b) for h, n, b in zip(chunk, tokens, blobs)])
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
    return {"needed": len(needed), "embedded": len(missing),
            "seconds": time.perf_counter() - started}


def finish(conn: sqlite3.Connection, embedder, made: dict, *,
           manage_transaction: bool = True) -> dict:
    # Prune vectors no window needs, record the run, and report.
    if manage_transaction:
        conn.execute("BEGIN IMMEDIATE")
    try:
        # Nothing about a message outlives it here: a vector no window needs —
        # its messages deleted, or made by a model no longer pinned — goes.
        pruned = conn.execute(
            "DELETE FROM embedding_cache WHERE model != ?"
            " OR text_hash NOT IN (SELECT text_hash FROM windows)",
            (embedder.model_id,)).rowcount
        conn.execute(
            "INSERT INTO embedding_runs (run_at, model, needed, embedded, reused, pruned, seconds)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), embedder.model_id,
             made["needed"], made["embedded"], made["needed"] - made["embedded"], pruned,
             round(made["seconds"], 3)))
        if manage_transaction:
            conn.execute("COMMIT")
    except BaseException:
        if manage_transaction:
            conn.execute("ROLLBACK")
        raise
    cut, = conn.execute(
        "SELECT count(*) FROM embedding_cache WHERE model = ? AND tokens > ?",
        (embedder.model_id, embedder.max_tokens)).fetchone()
    return {"model": embedder.model_id, "windows": conn.execute(
                "SELECT count(*) FROM windows").fetchone()[0],
            "needed": made["needed"], "embedded": made["embedded"],
            "reused": made["needed"] - made["embedded"], "pruned": pruned,
            "seconds": made["seconds"], "cut_short": cut, "max_tokens": embedder.max_tokens}


def embed_windows(conn: sqlite3.Connection, embedder) -> dict:
    """Embed every window whose text the cache does not already hold usably."""
    made = embed_texts(conn, embedder, windows.texts(conn))
    return finish(conn, embedder, made)


def format_report(r: dict) -> str:
    rate = f"   ({r['embedded'] / r['seconds']:,.0f} a second)" if r["embedded"] and r["seconds"] else ""
    lines = [
        f"model                      {r['model']}",
        f"distinct window texts      {r['needed']:>6,}   (of {r['windows']:,} windows)",
        f"  embedded now             {r['embedded']:>6,}   in {r['seconds']:.1f}s{rate}",
        f"  reused from the cache    {r['reused']:>6,}",
        f"  longer than it reads     {r['cut_short']:>6,}   (only the first {r['max_tokens']} tokens count)",
    ]
    if r["pruned"]:
        lines.append(f"cached vectors removed     {r['pruned']:>6,}   (no window needs them any more)")
    return "\n".join(lines)
