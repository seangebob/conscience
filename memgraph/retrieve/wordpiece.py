"""BERT's uncased WordPiece tokenizer, which is what all-MiniLM-L6-v2 reads.

Written here rather than taken from Hugging Face's `tokenizers`, because that
package depends on `huggingface-hub` — a client for downloading from their
servers, with its own native transfer library — which a project whose rule is
"nothing leaves the machine" has no use for. The algorithm is small and fixed.

It reproduces the Rust implementation that sentence-transformers runs, not the
older Python one, which differs at the edges: a control character that is also
whitespace is removed, not turned into a space, and lowercasing happens one
character at a time, after accents are stripped. The test suite holds it to
the reference token for token (tests/fixtures/minilm_reference.json).
"""

import re
import unicodedata
from pathlib import Path

CLS, SEP, UNK, PAD = "[CLS]", "[SEP]", "[UNK]", "[PAD]"
# Matched in the raw text before anything else, case-sensitively, exactly as
# the reference does: someone typing "[MASK]" gets the special token.
SPECIALS = ("[PAD]", "[UNK]", "[CLS]", "[SEP]", "[MASK]")
_SPECIAL = re.compile("|".join(re.escape(s) for s in SPECIALS))
MAX_CHARS_PER_WORD = 100
PREFIX = "##"

_CJK = ((0x4E00, 0x9FFF), (0x3400, 0x4DBF), (0x20000, 0x2A6DF), (0x2A700, 0x2B73F),
        (0x2B740, 0x2B81F), (0x2B920, 0x2CEAF), (0xF900, 0xFAFF), (0x2F800, 0x2FA1F))


def _is_control(c: str) -> bool:
    return c not in "\t\n\r" and unicodedata.category(c).startswith("C")


def _is_whitespace(c: str) -> bool:
    # Unicode's White_Space, less the control characters already removed.
    return c in "\t\n\r\u2028\u2029" or unicodedata.category(c) == "Zs"


def _is_punctuation(c: str) -> bool:
    o = ord(c)
    return (33 <= o <= 47 or 58 <= o <= 64 or 91 <= o <= 96 or 123 <= o <= 126
            or unicodedata.category(c).startswith("P"))


def _is_cjk(c: str) -> bool:
    o = ord(c)
    return any(lo <= o <= hi for lo, hi in _CJK)


def normalize(text: str) -> str:
    """Clean, space out CJK, strip accents, lowercase — in the reference's order."""
    text = "".join(" " if _is_whitespace(c) else c for c in text
                   if c not in "\x00\ufffd" and not _is_control(c))
    text = "".join(f" {c} " if _is_cjk(c) else c for c in text)
    text = "".join(c for c in unicodedata.normalize("NFD", text)
                   if unicodedata.category(c) != "Mn")
    return "".join(c.lower() for c in text)


def pre_tokenize(text: str) -> list[str]:
    """Split on whitespace (dropped) and punctuation (kept, one per piece)."""
    words: list[str] = []
    for chunk in text.split(" "):
        word = ""
        for c in chunk:
            if _is_whitespace(c):     # lowercasing never makes one, but be exact
                if word:
                    words.append(word)
                word = ""
            elif _is_punctuation(c):
                if word:
                    words.append(word)
                words.append(c)
                word = ""
            else:
                word += c
        if word:
            words.append(word)
    return words


class WordPiece:
    def __init__(self, vocab_file: Path):
        tokens = Path(vocab_file).read_text(encoding="utf-8").split("\n")
        if tokens and tokens[-1] == "":
            tokens.pop()
        self.vocab = {token: i for i, token in enumerate(tokens)}
        self.cls, self.sep = self.vocab[CLS], self.vocab[SEP]
        self.unk, self.pad = self.vocab[UNK], self.vocab[PAD]

    def _word(self, word: str) -> list[int]:
        """Greedy longest match; a word with any unmatched part is one [UNK]."""
        if len(word) > MAX_CHARS_PER_WORD:
            return [self.unk]
        ids, start = [], 0
        while start < len(word):
            end = len(word)
            while end > start:
                piece = word[start:end] if start == 0 else PREFIX + word[start:end]
                if piece in self.vocab:
                    ids.append(self.vocab[piece])
                    break
                end -= 1
            else:
                return [self.unk]
            start = end
        return ids

    def ids(self, text: str) -> list[int]:
        """Token ids without [CLS]/[SEP], and without truncation."""
        out: list[int] = []
        pos = 0
        for special in _SPECIAL.finditer(text):
            out += self._text(text[pos:special.start()])
            out.append(self.vocab[special.group()])
            pos = special.end()
        return out + self._text(text[pos:])

    def _text(self, text: str) -> list[int]:
        return [i for word in pre_tokenize(normalize(text)) for i in self._word(word)]

    def frame(self, ids: list[int], max_tokens: int) -> list[int]:
        """[CLS] ids [SEP], cut to `max_tokens` in all — the model's input."""
        return [self.cls, *ids[:max_tokens - 2], self.sep]

    def encode(self, text: str, max_tokens: int) -> list[int]:
        return self.frame(self.ids(text), max_tokens)
