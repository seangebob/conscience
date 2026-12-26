# M7.4: fit the similarity cut to half the owner's labels and measure it on the other half. Uses
# balanced accuracy, since few labels are "not shown".

import hashlib
import math
from dataclasses import dataclass

from conscience.ground import checks
from conscience.ground.checks import BAR, verdict  # noqa: F401  (BAR: still calibrate.BAR)

NEVER_BELOW = -1.0             # a cut that switches similarity off: the judge decides all


@dataclass(frozen=True)
class Labelled:
    key: str
    similarity: float
    judge: str | None
    label: str                  # the owner's: supported / unsupported


@dataclass(frozen=True)
class Fit:
    low: float
    fitted_on: int
    tested_on: int
    agreement: float            # held out
    interval: tuple[float, float]
    judge_alone: float | None   # held out, balanced; None when no judge was asked
    similarity_alone: float     # held out, balanced, its own cut fitted on the fitting half
    balanced: float             # held out
    caught: tuple[int, int]     # held out: owner's "not shown" the verifier also called unsupported
    false_alarms: tuple[int, int]   # held out: owner's "shown" the verifier called unsupported
    baseline: float             # held out: plain agreement of calling everything supported

    @property
    def meets_bar(self) -> bool:
        # Whether the fit passes the milestone's bar (checks.meets_bar).
        return checks.meets_bar(self.agreement, self.baseline)


def held_out(key: str) -> bool:
    """Fixed by the key, half and half: True for the labels the fit never sees."""
    return int(hashlib.sha256(f"fold\x00{key}".encode()).hexdigest()[:8], 16) % 2 == 1


def agreement(rows: list[Labelled], low: float) -> float:
    if not rows:
        return 0.0
    return sum(verdict(r.similarity, r.judge, low)[0] == r.label for r in rows) / len(rows)


def similarity_agreement(rows: list[Labelled], cut: float) -> float:
    """Similarity alone, for comparison: at or above `cut` supported, below it not."""
    if not rows:
        return 0.0
    return sum(("supported" if r.similarity >= cut else "unsupported") == r.label
               for r in rows) / len(rows)


def balanced(rows: list[Labelled], low: float, score=None) -> float:
    """Mean of the agreement on each kind of label present: one class cannot carry it."""
    groups = [[r for r in rows if r.label == kind] for kind in ("supported", "unsupported")]
    groups = [g for g in groups if g]
    score = score or agreement
    return sum(score(g, low) for g in groups) / len(groups) if groups else 0.0


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% interval for a proportion, sound at small n and near 0 or 1."""
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (max(0.0, centre - half), min(1.0, centre + half))


def fit(rows: list[Labelled]) -> Fit | None:
    """The cut fitted on one half, scored on the other. None if either half is empty."""
    tune = [r for r in rows if not held_out(r.key)]
    test = [r for r in rows if held_out(r.key)]
    if not tune or not test:
        return None
    cuts = sorted({NEVER_BELOW, *(r.similarity for r in tune)})
    # Ties: the lowest cut, which leaves the most to the judge.
    low = max(cuts, key=lambda t: (balanced(tune, t), -t))
    single = max(cuts, key=lambda t: (balanced(tune, t, similarity_agreement), -t))
    asked = any(r.judge is not None for r in rows)    # asked, even if never a plain yes/no
    called = [verdict(r.similarity, r.judge, low)[0] for r in test]
    k = sum(c == r.label for c, r in zip(called, test))
    shown = [c for c, r in zip(called, test) if r.label == "supported"]
    not_shown = [c for c, r in zip(called, test) if r.label == "unsupported"]
    return Fit(low, len(tune), len(test), k / len(test), wilson(k, len(test)),
               balanced(test, NEVER_BELOW) if asked else None,
               balanced(test, single, similarity_agreement), balanced(test, low),
               (not_shown.count("unsupported"), len(not_shown)),
               (shown.count("unsupported"), len(shown)),
               len(shown) / len(test))
