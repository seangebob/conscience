# Synthetic weekly series with known changepoints and the real data's statistics, so tuning never
# reads real relationships.

import math

import numpy as np

WEEKS = 153
SHAPES = ("steady", "faded", "new", "reawakened", "seasonal")


def _week_counts(on: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """A hurdle model: is the week active at all, then how many messages."""
    on_p = rng.uniform(0.2, 0.5)          # share of weeks active while "on"
    off_p = rng.uniform(0.0, 0.02)        # the stray message while "off"
    mu = rng.lognormal(math.log(12), 0.8)  # messages in an active week
    # Negative binomial with variance/mean spread from ~10 to ~100: the real
    # data's tail is where a detector goes wrong, so it must be in here too.
    r = max(mu / rng.lognormal(math.log(25), 0.8), 0.02)
    counts = np.zeros(len(on), dtype=int)
    for week, is_on in enumerate(on):
        if rng.random() < (on_p if is_on else off_p):
            n = 0
            while n == 0:
                n = rng.negative_binomial(r, r / (r + mu))
            counts[week] = n
    return counts


def synthetic(shape: str, rng: np.random.Generator, weeks: int = WEEKS):
    """(counts, true on/off per week, the weeks where it switched)."""
    on = np.zeros(weeks, dtype=bool)
    if shape == "steady":
        on[:] = True
    elif shape == "faded":
        on[: rng.integers(30, weeks - 25)] = True
    elif shape == "new":
        on[rng.integers(25, weeks - 30):] = True
    elif shape == "reawakened":
        a = rng.integers(20, 60)
        b = a + rng.integers(20, 50)
        on[:a] = True
        on[b:] = True
    elif shape == "seasonal":
        start = rng.integers(0, 40)
        for year in range(3):
            first = start + 52 * year
            on[first:first + rng.integers(4, 9)] = True
    else:
        raise ValueError(shape)
    switches = [w for w in range(1, weeks) if on[w] != on[w - 1]]
    return _week_counts(on, rng), on, switches
