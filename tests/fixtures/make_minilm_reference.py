"""Regenerate minilm_reference.json: what the real model says, for our code to match.

Not part of the test suite, and not runnable in the project's environment on
purpose — it needs sentence-transformers and PyTorch, which conscience does not
depend on. Run it in a throwaway environment, with network, from the repo root:

    uv venv /tmp/ref && VIRTUAL_ENV=/tmp/ref uv pip install sentence-transformers
    /tmp/ref/bin/python tests/fixtures/make_minilm_reference.py

Every string below is made up. Each one aims at a place where a tokenizer
written from scratch could quietly disagree with the reference.
"""

import json
import sys
from pathlib import Path

import sentence_transformers
import torch
from sentence_transformers import SentenceTransformer

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from conscience.retrieve.model import REPO, REVISION  # noqa: E402

CASES = [
    "hey are you free this weekend?",
    "lol ok",
    "Café au lait in Zürich — naïve résumé",
    "I'M SO EXCITED!!!! 🎉🎉",
    "lol😂 that's hilarious",
    "can't won't shouldn't y'all",
    "https://example.com/path?q=1&x=2",
    "call me at 555-0100 or email a.b@example.org",
    "東京に行きたい and 北京",
    "tab\tseparated\nnew line\r\ncrlf",
    "zero\u200bwidth and non\u00a0breaking and line\u2028sep",
    "control\x0bchar\x1fhere\x85next",
    "İstanbul ΟΔΟΣ Straße ǅ ﬁne",
    "supercalifragilisticexpialidocious antidisestablishmentarianism",
    "a" * 120,
    "[MASK] and [CLS] literally, and [mask] lowercase",
    "€100 for 2 tickets © 2024 ™",
    "",
    "   ",
    "👍🏽 👨\u200d👩\u200d👧 ❤️",
    "omg that was so good " * 60,
    "Did you see the game last night? Unreal ending.\nYeah I couldn't believe it\n"
    "We should go to one next season",
    "¿Qué tal? ¡Muy bien! «quotes» „German“ ‘single’",
    "x_y snake_case and kebab-case and CamelCase",
    "numbers 3.14159 1,000,000 2nd 21st",
    "\ufffd replacement char and \x00 nul",
    "مرحبا שלום",
    "안녕하세요 반가워요",
    "नमस्ते दोस्त",
    "hello...world--foo",
]

# Embedding every case would make the fixture large for no extra coverage:
# these are the ones whose meaning the model has to get right.
EMBED = [0, 1, 2, 3, 4, 8, 12, 17, 19, 20, 21, 22]


def _one_item_per_line(out: dict) -> str:
    """Valid JSON a reviewer can read: one case or one vector per line."""
    dump = lambda v: json.dumps(v, ensure_ascii=False)  # noqa: E731
    lines = [f"  {dump(k)}: {dump(v)}," for k, v in out.items()
             if k not in ("cases", "embeddings")]
    lines.append('  "cases": [')
    lines.append(",\n".join(f"    {dump(c)}" for c in out["cases"]))
    lines.append("  ],")
    lines.append('  "embeddings": {')
    lines.append(",\n".join(f"    {dump(k)}: {dump(v)}" for k, v in out["embeddings"].items()))
    lines.append("  }")
    return "{\n" + "\n".join(lines) + "\n}\n"


def main() -> None:
    model = SentenceTransformer(REPO, revision=REVISION, device="cpu")
    ids = [model.tokenize([text])["input_ids"][0].tolist() for text in CASES]
    vectors = model.encode([CASES[i] for i in EMBED], normalize_embeddings=False,
                           convert_to_numpy=True)
    out = {
        "repo": REPO,
        "revision": REVISION,
        "max_seq_length": model.max_seq_length,
        "generated_with": {"sentence-transformers": sentence_transformers.__version__,
                           "torch": torch.__version__},
        "cases": [{"text": text, "ids": ids[i]} for i, text in enumerate(CASES)],
        "embeddings": {str(i): [round(float(v), 5) for v in vec]
                       for i, vec in zip(EMBED, vectors)},
    }
    path = Path(__file__).with_name("minilm_reference.json")
    path.write_text(_one_item_per_line(out), encoding="utf-8")
    print(f"wrote {path}: {len(CASES)} tokenizations, {len(EMBED)} embeddings")


if __name__ == "__main__":
    main()
