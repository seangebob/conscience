# M6.1: keep only sentences that cite messages the model was shown. Bad lines are rejected, never
# repaired.

import re
from dataclasses import dataclass

UNCITED, UNKNOWN, MALFORMED, PREAMBLE = "uncited", "unknown_citation", "malformed", "preamble"
REASONS = (UNCITED, UNKNOWN, MALFORMED, PREAMBLE)
MIN_WORDS = 3        # "Yes. [3]" is not a statement about anyone

_MARKER = re.compile(r"^(?:[-*•]|\d{1,2}[.)])\s+")
# The sentence, then one bracket of numbers ending the line; a closing period
# after the bracket is tolerated. No brackets inside the sentence itself.
_CITED = re.compile(r"^(?P<text>[^\[\]]*?\S)\s*\[(?P<numbers>[^\[\]]*)\]\s*\.?\s*$")
_NUMBERS = re.compile(r"^\s*\d+(?:\s*,\s*\d+)*\s*$")
_TERMINAL = re.compile(r'''[.!?。！？]+["”’')]*$''')
_TITLE = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St)\.(?=\s+[A-ZÀ-ÖØ-Þ])")
_ABBREVIATION = re.compile(r"\b(?:e\.g|i\.e)\.(?=\s+[a-z0-9])")


def one_sentence(text: str) -> bool:
    # Reject a line that holds more than one sentence. Decimals and common abbreviations are
    # allowed.
    body = _TERMINAL.sub("", text.rstrip())
    allowed = {i for pattern in (_TITLE, _ABBREVIATION)
               for match in pattern.finditer(body)
               for i in range(match.start(), match.end()) if body[i] == "."}
    for i, char in enumerate(body):
        if char not in ".!?。！？":
            continue
        decimal = (char == "." and i > 0 and i + 1 < len(body)
                   and body[i - 1].isdigit() and body[i + 1].isdigit())
        if i not in allowed and not decimal:
            return False
    return True


@dataclass(frozen=True)
class Sentence:
    text: str
    numbers: tuple[int, ...]      # 1-based, into what the prompt showed


@dataclass(frozen=True)
class Rejected:
    line: str
    reason: str


def parse(output: str, shown: int) -> tuple[list[Sentence], list[Rejected]]:
    """Accepted sentences and rejected lines, both in the order written."""
    accepted: list[Sentence] = []
    rejected: list[Rejected] = []
    for raw in output.splitlines():
        line = _MARKER.sub("", raw.strip(), count=1).strip()
        if not line:
            continue
        if "[" not in line and "]" not in line:
            rejected.append(Rejected(line, PREAMBLE if line.endswith(":") else UNCITED))
            continue
        found = _CITED.match(line)
        if (not found or not _NUMBERS.match(found["numbers"])
                or len(re.findall(r"\w+", found["text"])) < MIN_WORDS
                or not one_sentence(found["text"])):
            rejected.append(Rejected(line, MALFORMED))
            continue
        numbers = tuple(sorted({int(n) for n in found["numbers"].split(",")}))
        if any(not 1 <= n <= shown for n in numbers):
            rejected.append(Rejected(line, UNKNOWN))
            continue
        accepted.append(Sentence(found["text"].strip(), numbers))
    return accepted, rejected
