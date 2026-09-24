"""A stand-in for the real embedder: deterministic, instant, and it keeps count.

Retrieval's own logic — which windows exist, what is cached, what is picked —
does not depend on the model being MiniLM, so its tests do not load it. The
real model is held to its reference in test_embed.py. This one records every
text it was asked to embed, which is how a test proves a re-run embedded only
what changed.
"""

import hashlib

import numpy as np


class FakeEmbedder:
    model_id = "fake-embedder@test"
    dim = 32
    max_tokens = 12     # small, so a test can write a window longer than it reads

    def __init__(self, fail_after: int | None = None):
        self.embedded: list[str] = []
        self.fail_after = fail_after   # raise once this many texts are done

    def encode(self, texts, batch_size=32, *, return_tokens=False):
        if self.fail_after is not None and len(self.embedded) + len(texts) > self.fail_after:
            raise KeyboardInterrupt("interrupted mid-run")
        self.embedded.extend(texts)
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            for word in text.lower().split():
                out[row, int(hashlib.sha256(word.encode()).hexdigest(), 16) % self.dim] += 1
            if not out[row].any():
                out[row, 0] = 1
        out /= np.linalg.norm(out, axis=1, keepdims=True)
        tokens = [len(t.split()) + 2 for t in texts]
        return (out, tokens) if return_tokens else out
