"""M4.2: where a relationship's pace changed, and what shape that makes.

Weekly counts here are extremely bursty — the variance of an active week's
count is ~20x its mean — so a changepoint detector run on raw counts finds one
at every burst. Three decisions follow from that, each chosen by measuring
against synthetic series with the same statistics as the real ones
(tests/fixtures/series.py), since tuning on the real relationships would mean
reading them:

  signal   whether a week had any message at all, not how many. A friendship
           is not closer in a week someone sent forty photos.
  penalty  scaled by each series' own variance, so a quiet relationship and a
           chatty one are judged against their own noise.
  meaning  segments are then read as "on" or "off" from the raw data, and only
           a switch between the two counts as a change of shape.
"""

import math
from dataclasses import dataclass

import numpy as np

# Chosen by calibration sweeps against synthetic series with the real data's
# statistics; the tables are in the M4.2 notes in docs/milestone.md.
SIGNAL = "active"        # 'active' | 'log1p' | 'anscombe' — active won by 6 points
COST = "l2"              # beat the milestone's suggested 'rbf' by 6 points
PENALTY = 1.2            # x series variance x log(n)
MIN_SIZE = 4             # weeks: nothing shorter is a regime
OFF_RATE = 0.08          # a segment active in fewer weeks than this is "off"
MIN_ACTIVE = 2           # active weeks before a segment is a regime: one message is not
MIN_QUIET = 12           # weeks of silence at the end before a relationship has faded
MIN_LEAD = 12            # weeks of silence at the start before one is new
SEASON = 52
SEASON_SLACK = 6
MAX_BURST = 13           # a seasonal burst is a stretch of weeks, not a season
SEASON_WINDOW = 8        # weeks: the same stretch of the year...
SEASON_SHARE = 0.7       # ...holding this share of all activity, every year

@dataclass
class Segment:
    start: int           # first week, inclusive
    end: int             # last week, exclusive
    active_rate: float   # share of weeks with any message
    rate: float          # messages per week
    on: bool

    @property
    def length(self) -> int:
        return self.end - self.start


def transform(counts: np.ndarray, how: str = SIGNAL) -> np.ndarray:
    if how == "active":
        return (counts > 0).astype(float)
    if how == "log1p":
        return np.log1p(counts)
    if how == "anscombe":
        return 2 * np.sqrt(counts + 3 / 8)
    raise ValueError(how)


def detect(counts: np.ndarray, *, signal: str = SIGNAL, cost: str = COST,
           penalty: float = PENALTY, min_size: int = MIN_SIZE) -> list[int]:
    """Week indices where a new regime begins (never 0 or len)."""
    y = transform(counts, signal)
    # l2 is measured in the signal's own units, so its penalty is scaled by
    # the series' variance; rbf's kernel cost is already unit-free.
    scale = y.var() if cost == "l2" else 1.0
    if y.var() == 0 or len(y) < 2 * min_size:
        return []
    pen = penalty * scale * math.log(len(y))
    if cost == "l2":
        return _pelt_l2(y, pen, min_size)
    import ruptures

    algo = ruptures.Pelt(model=cost, min_size=min_size, jump=1).fit(y.reshape(-1, 1))
    return algo.predict(pen=pen)[:-1]


def _pelt_l2(y: np.ndarray, pen: float, min_size: int) -> list[int]:
    """PELT with the l2 cost: ruptures' answer, break for break, without
    measuring every candidate segment's variance from scratch.

    Prefix sums of y and y² give a segment's cost in constant time, and every
    candidate for one week is costed in a single array operation.

    On/off weeks make ties: two different cuts of the same weeks can cost
    exactly the same, and ruptures then keeps whichever its rounding left
    smaller. Prefix sums round differently, so on their own they move a few
    changepoints. Wherever a choice is closer than rounding can tell, it is
    therefore made on ruptures' own arithmetic (`exact`). Most ties are cuts
    inside one unbroken silence, whose cost needs no measuring: it is 0.
    """
    n = len(y)
    sums, squares = np.r_[0.0, np.cumsum(y)], np.r_[0.0, np.cumsum(y * y)]
    near = 1e-9 * (1 + squares[-1] + n * pen)       # far above rounding, far below a real gap
    column = y.reshape(-1, 1)
    # Where the unbroken run of 0s, or of 1s, up to each week began. Only those
    # two: the variance of any other repeated value can round to more than 0.
    run_start = [0] * (n + 1)
    for t in range(2, n + 1):
        same = y[t - 1] == y[t - 2] and y[t - 1] in (0.0, 1.0)
        run_start[t] = run_start[t - 1] if same else t - 1
    total = np.full(n + 1, np.inf)                  # cheapest cost of the first t weeks
    exact_total = np.full(n + 1, np.inf)            # the same, summed as ruptures does
    total[0] = exact_total[0] = 0.0
    came_from = [0] * (n + 1)

    def exact(starts: np.ndarray, end: int) -> np.ndarray:
        """The cost of the first `end` weeks, cut last at each of `starts`, on
        ruptures' arithmetic."""
        cost = np.zeros(len(starts))
        for i in np.flatnonzero(starts < run_start[end]):
            start = int(starts[i])
            cost[i] = column[start:end].var(axis=0).sum() * (end - start)
        return exact_total[starts] + (cost + pen)

    candidates = np.array([0])
    for end in range(min_size, n + 1):
        if end >= 2 * min_size:
            candidates = np.append(candidates, end - min_size)
        s = sums[end] - sums[candidates]
        costs = (total[candidates] + squares[end] - squares[candidates]
                 - s * s / (end - candidates) + pen)
        tied = np.flatnonzero(costs <= costs.min() + near)
        tied_costs = exact(candidates[tied], end)
        best = tied[tied_costs.argmin()]
        total[end], exact_total[end] = costs[best], tied_costs.min()
        came_from[end] = int(candidates[best])
        # A candidate dearer than the best by more than one penalty never wins again.
        spare = total[end] + pen - costs
        keep = spare >= 0
        close = np.flatnonzero(np.abs(spare) <= near)
        if len(close):
            keep[close] = exact(candidates[close], end) <= exact_total[end] + pen
        candidates = candidates[keep]
    breaks = []
    end = came_from[n]
    while end:
        breaks.append(end)
        end = came_from[end]
    return breaks[::-1]


def _span(counts: np.ndarray, start: int, end: int, on: bool) -> "Segment":
    window = counts[start:end]
    return Segment(start, end, float((window > 0).mean()), float(window.mean()), on)


def segments(counts: np.ndarray, breaks: list[int], *, off_rate: float = OFF_RATE,
             min_active: int = MIN_ACTIVE, min_gap: int = MIN_QUIET) -> list[Segment]:
    """Read each regime off the raw counts, then merge neighbours in the same state.

    A segment is "on" only if it has enough active weeks in absolute terms as
    well as in proportion: a lone message inside a short segment is 25% active
    and still not a regime. Without that, one stray text in a long silence
    turned "new" into "reawakened" 23 times in 60 on the calibration set.

    A quiet spell between two active stretches must last `min_gap` weeks to
    count, the same as a silence at either end — otherwise it is folded into
    the activity around it. On the real data, a parent texted almost every
    week was called "reawakened" after an 8-week pause: statistically clear,
    because the relationship was so busy, and meaningless all the same. The
    calibration never caught it because every gap it planted was 20+ weeks.
    """
    edges = [0, *breaks, len(counts)]
    raw = []
    for start, end in zip(edges, edges[1:]):
        window = counts[start:end]
        active_weeks = int((window > 0).sum())
        active = active_weeks / len(window)
        raw.append(Segment(start, end, active, float(window.mean()),
                           active >= off_rate and active_weeks >= min_active))
    merged: list[Segment] = []
    for seg in raw:
        if merged and merged[-1].on == seg.on:
            merged[-1] = _span(counts, merged[-1].start, seg.end, seg.on)
        else:
            merged.append(seg)
    # States alternate now, so every inner "off" sits between two "on"s.
    i = 1
    while i < len(merged) - 1:
        if not merged[i].on and merged[i].length < min_gap:
            merged[i - 1:i + 2] = [_span(counts, merged[i - 1].start, merged[i + 1].end, True)]
        else:
            i += 1
    return merged


def _seasonal(segs: list[Segment]) -> bool:
    """Three short bursts, a year apart. Three years of data allow no fewer."""
    bursts = [s for s in segs if s.on and s.length <= MAX_BURST]
    if len(bursts) < 3 or len(bursts) != sum(s.on for s in segs):
        return False
    centres = [(s.start + s.end) / 2 for s in bursts]
    gaps = [b - a for a, b in zip(centres, centres[1:])]
    return all(abs(g - SEASON) <= SEASON_SLACK for g in gaps)


def _weeks_with_messages(seg: Segment) -> int:
    return round(seg.active_rate * seg.length)


def classify(segs: list[Segment], weeks: int, *, counts: np.ndarray | None = None,
             label=None) -> tuple[str, str]:
    """(shape, why). Where the relationship is now decides first.

    `why` is written for a person checking it against their memory, so it
    says a date where it can (`label` turns a week index into one) and never
    calls a stretch silent that had a message in it: "quiet" is a regime,
    "silent" is a claim about every week.
    """
    label = label or (lambda w: f"week {w}")
    on = [s for s in segs if s.on]
    if not on:
        return "steady", "no regime clear of the noise"
    pattern = "-".join("on" if s.on else "off" for s in segs)
    if _seasonal(segs):
        return "seasonal", f"{len(on)} bursts about a year apart ({pattern})"
    last, first = segs[-1], segs[0]
    if not last.on and last.length >= MIN_QUIET:
        strays = _weeks_with_messages(last)
        if not strays:
            return "faded", f"silent since {label(last.start)}, {last.length} weeks ({pattern})"
        latest = (last.start + int(np.flatnonzero(counts[last.start:])[-1])
                  if counts is not None else None)
        tail = f", the last in {label(latest)}" if latest is not None else ""
        return "faded", (f"quiet since {label(last.start)}, {last.length} weeks — messages in"
                         f" only {strays} of them{tail} ({pattern})")
    gaps = [s for s in segs[1:-1] if not s.on and s.length >= MIN_QUIET]
    if gaps:
        gap = max(gaps, key=lambda g: g.length)
        return "reawakened", (f"quiet for {gap.length} weeks from {label(gap.start)},"
                              f" back in {label(gap.end)} ({pattern})")
    if not first.on and first.length >= MIN_LEAD:
        strays = _weeks_with_messages(first)
        if not strays:
            return "new", f"began in {label(first.end)} ({pattern})"
        return "new", (f"took off in {label(first.end)}, after messages in {strays} earlier"
                       f" week{'s' if strays > 1 else ''} ({pattern})")
    return "steady", f"no silence of {MIN_QUIET}+ weeks ({pattern})"


def seasonal_by_year(counts: np.ndarray, *, width: int = SEASON_WINDOW,
                     share: float = SEASON_SHARE) -> str | None:
    """Active in the same stretch of every year, and mostly only then.

    Checked on the raw weeks rather than on the segments, because a seasonal
    burst is often only one or two active weeks and the segmentation drops the
    sparsest of them. Reading segments alone caught 25% of seasonal
    relationships and called the rest "faded" — they are quiet between seasons,
    which is true and misleading. Folding by year catches 75%, and on the
    calibration series it never once called a relationship seasonal that was
    not.
    """
    active = counts > 0
    total = int(active.sum())
    cycles = (len(counts) - width) // SEASON + 1
    if total < 3 or cycles < 3:
        return None
    for phase in range(SEASON):
        if phase + (cycles - 1) * SEASON + width > len(counts):
            break
        per_year = [int(active[phase + k * SEASON: phase + k * SEASON + width].sum())
                    for k in range(cycles)]
        if min(per_year) >= 1 and sum(per_year) / total >= share:
            return (f"{sum(per_year)} of {total} active weeks fall in the same {width} weeks"
                    f" of the year, {cycles} years running")
    return None


def shape_of(counts: np.ndarray, *, label=None, **knobs) -> tuple[str, str, list[Segment]]:
    breaks = detect(counts, **{k: v for k, v in knobs.items()
                               if k in ("signal", "cost", "penalty", "min_size")})
    segs = segments(counts, breaks, **{k: v for k, v in knobs.items()
                                       if k in ("off_rate", "min_active", "min_gap")})
    pattern = "-".join("on" if s.on else "off" for s in segs)
    yearly = seasonal_by_year(counts)
    if yearly:
        return "seasonal", f"{yearly} ({pattern})", segs
    shape, why = classify(segs, len(counts), counts=counts, label=label)
    return shape, why, segs
