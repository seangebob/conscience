"""M5.1: text in, a 384-number meaning out, on this machine's CPU.

all-MiniLM-L6-v2 run through ONNX Runtime rather than PyTorch: the same
network and the same weights, as a ~15 MB runtime instead of several hundred
megabytes of training framework that inference never uses. What
sentence-transformers adds on top of the network is reproduced here — the
average of the token vectors, ignoring padding, scaled to length 1 — and the
test suite holds the result to the real sentence-transformers output.
"""

from pathlib import Path

import numpy as np

from memgraph.retrieve import model
from memgraph.retrieve.wordpiece import WordPiece


class Embedder:
    """The pinned model, verified and loaded. Anything with `model_id`, `dim`
    and `encode` can stand in for it — the tests use a cheap fake."""

    model_id = model.MODEL_ID
    dim = model.DIM

    def __init__(self, path: Path | None = None, *, threads: int = 0):
        import onnxruntime as ort   # imported late: only this class needs it

        path = Path(path) if path is not None else model.require()
        self.tokenizer = WordPiece(path / "vocab.txt")
        options = ort.SessionOptions()
        options.log_severity_level = 3        # errors only
        options.intra_op_num_threads = threads   # 0: one per core
        self.session = ort.InferenceSession(
            str(path / "model.onnx"), options, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.session.get_inputs()}

    def encode(self, texts: list[str], batch_size: int = 32) -> np.ndarray:
        """One unit-length float32 row per text, in the order given."""
        ids = [self.tokenizer.encode(t, model.MAX_TOKENS) for t in texts]
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        # Similar lengths batched together, so little of each batch is padding.
        order = sorted(range(len(ids)), key=lambda i: len(ids[i]))
        for start in range(0, len(order), batch_size):
            batch = order[start:start + batch_size]
            out[batch] = self._run([ids[i] for i in batch])
        return out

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
