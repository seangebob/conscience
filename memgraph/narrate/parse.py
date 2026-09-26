"""M6.1: read what the model wrote, and keep only sentences that cite what it saw.

Parsing is where "every sentence carries a citation" becomes structural rather
than hoped for. Each line is either a sentence ending in the numbers of the
messages behind it, all of which the model was shown — or it is rejected,
with the reason, and never repaired. Adding a citation the model did not
write, or dropping the one number it got wrong and keeping the rest, would
record a source the model never used: its failures to cite are the finding M7
measures, not noise to clean up.

The only thing forgiven is layout: a leading bullet or list number is not part
of what the model claimed, so it is removed before the line is read.
"""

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
                or len(re.findall(r"\w+", found["text"])) < MIN_WORDS):
            rejected.append(Rejected(line, MALFORMED))
            continue
        numbers = tuple(sorted({int(n) for n in found["numbers"].split(",")}))
        if any(not 1 <= n <= shown for n in numbers):
            rejected.append(Rejected(line, UNKNOWN))
            continue
        accepted.append(Sentence(found["text"].strip(), numbers))
    return accepted, rejected
