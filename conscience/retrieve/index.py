"""M5.3: every window's vector in one NumPy matrix.

At a few thousand windows a flat matrix is the whole index: comparing one
window with all the others is a single matrix product, well under a
millisecond, and there is nothing to build, tune or keep in step. The vectors
are unit length, so cosine similarity is the dot product.
"""

import sqlite3

import numpy as np

from conscience.retrieve.embed import from_blob


class MissingVectors(RuntimeError):
    pass


class Index:
    def __init__(self, window_ids: list[int], matrix: np.ndarray):
        self.row = {w: i for i, w in enumerate(window_ids)}
        self.matrix = matrix

    @classmethod
    def load(cls, conn: sqlite3.Connection, model_id: str) -> "Index":
        """All windows, each with the vector the named model made of its text."""
        rows = conn.execute(
            "SELECT w.id, c.vector FROM windows w LEFT JOIN embedding_cache c"
            " ON c.model = ? AND c.text_hash = w.text_hash ORDER BY w.id", (model_id,)).fetchall()
        missing = sum(vector is None for _, vector in rows)
        if missing:
            raise MissingVectors(
                f"{missing} window(s) have no embedding from {model_id}."
                " Run `uv run python -m conscience retrieve`, which embeds them first.")
        matrix = (np.vstack([from_blob(v) for _, v in rows]) if rows
                  else np.zeros((0, 0), dtype=np.float32))
        return cls([w for w, _ in rows], matrix)

    def vectors(self, window_ids: list[int]) -> np.ndarray:
        return self.matrix[[self.row[w] for w in window_ids]]

    def similarity(self, a: list[int], b: list[int]) -> np.ndarray:
        """Cosine similarity of every window in `a` with every window in `b`."""
        return self.vectors(a) @ self.vectors(b).T
