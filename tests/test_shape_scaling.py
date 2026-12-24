"""`conscience shape` on long histories: faster, and the same answers.

The code it replaced is kept here, as the reference: ruptures' own PELT, which
measured every segment's variance from scratch, and the two queries per change
that found the messages either side of it. scripts/bench_shape.py times them.
"""

import io
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest

from conscience.signal import shapes, verify
from conscience.signal.changepoints import MIN_SIZE, PENALTY, detect, transform
from conscience.signal.frequency import WEEK
from tests.fixtures.memdb import add_message
from tests.test_shapes import ADA, BOB, MONDAY, mem, shaped, talk  # noqa: F401  (mem is a fixture)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))


def old_detect(counts, *, signal="active", cost="l2", penalty=PENALTY, min_size=MIN_SIZE):
    import ruptures

    y = transform(counts, signal)
    scale = y.var() if cost == "l2" else 1.0
    if y.var() == 0 or len(y) < 2 * min_size:
        return []
    algo = ruptures.Pelt(model=cost, min_size=min_size, jump=1).fit(y.reshape(-1, 1))
    return algo.predict(pen=penalty * scale * math.log(len(y)))[:-1]


def old_brackets(conn, changes):
    def one(person_id, kind, boundary):
        before = conn.execute(
            "SELECT message_id FROM person_messages WHERE person_id = ? AND chat_kind = ?"
            " AND ts_unix < ? ORDER BY ts_unix DESC, message_id DESC LIMIT 1",
            (person_id, kind, boundary)).fetchone()
        after = conn.execute(
            "SELECT message_id FROM person_messages WHERE person_id = ? AND chat_kind = ?"
            " AND ts_unix >= ? ORDER BY ts_unix, message_id LIMIT 1",
            (person_id, kind, boundary)).fetchone()
        return (before[0] if before else None), (after[0] if after else None)
    return {(*key, date): one(*key, date) for key, dates in changes.items() for date in dates}


# -- the detector -------------------------------------------------------------

def blocks(*widths, first=1):
    return np.concatenate([np.full(w, (first + i) % 2) for i, w in enumerate(widths)])


def test_a_tie_is_broken_as_before():
    """Two cuts of these weeks, at 42 or at 51, cost the same. Prefix sums alone pick 42."""
    x = blocks(6, 6, 12, 3, 6, 9, 3, 6, 3, 3, 3)
    assert detect(x) == old_detect(x) == [6, 12, 33, 51]


def series(kind, r):
    n = int(r.integers(8, 170))
    if kind == "random":
        return (r.random(n) < np.repeat(r.choice([0, .05, .3, .8, 1], n // 10 + 1), 10)[:n]).astype(int)
    if kind == "equal blocks":                       # the most ties
        width = int(r.integers(2, 15))
        return np.repeat(r.integers(0, 2, n // width + 1), width)[:n]
    if kind == "mirrored":
        half = blocks(*r.integers(1, 20, 6))
        return np.r_[half, half[::-1]]
    return np.tile(r.integers(0, 2, int(r.integers(2, 30))), n)[:n]                # repeating


@pytest.mark.parametrize("kind", ["random", "equal blocks", "mirrored", "repeating"])
def test_every_changepoint_is_where_it_was(kind):
    r = np.random.default_rng(30)
    for _ in range(60):
        x = series(kind, r)
        assert detect(x) == old_detect(x), x.tolist()


def test_other_signals_and_settings_agree_too():
    r = np.random.default_rng(31)
    for _ in range(20):
        x = r.negative_binomial(.3, .05, 120) * (np.arange(120) // 25 % 2)
        for knobs in ({"signal": "log1p"}, {"signal": "anscombe"}, {"penalty": 0.4}, {"min_size": 7}):
            assert detect(x, **knobs) == old_detect(x, **knobs), (knobs, x.tolist())


# -- the messages either side --------------------------------------------------

def test_brackets_are_the_ones_two_queries_per_change_found(mem):  # noqa: F811
    """Dates with nothing between them, before everything and after everything,
    and messages sent in the same second and exactly on a date."""
    talk(mem, ADA, [3, 4, 9, 30])
    for w in (9, 30, 30):
        add_message(mem, sender=ADA, counterpart=ADA, ts=MONDAY + w * WEEK)
    talk(mem, BOB, [5, 40])
    shaped(mem)
    people = [p for (p,) in mem.execute("SELECT DISTINCT person_id FROM person_messages")]
    dates = [MONDAY + w * WEEK for w in (0, 3, 4, 9, 12, 15, 30, 31, 60)]
    changes = {(p, "direct"): dates for p in people}
    assert shapes._brackets(mem, changes) == old_brackets(mem, changes)
    assert shapes._brackets(mem, {}) == {}


def test_the_messages_are_read_a_fixed_number_of_times(mem):  # noqa: F811
    """However many changes there are: each read is of every message."""
    def reads(work):
        seen = []
        mem.set_trace_callback(lambda sql: seen.append(sql) if "person_messages" in sql else None)
        try:
            work()
        finally:
            mem.set_trace_callback(None)
        return len(seen)

    talk(mem, ADA, [*range(20), *range(50, 80), *range(110, 140)])
    talk(mem, BOB, [*range(30), *range(70, 100), 160])
    report = shaped(mem)
    assert report["changepoints"] >= 6
    assert reads(lambda: shapes.build_shapes(mem)) == 1
    assert reads(lambda: verify.check_brackets_are_true(mem)) == 1
    assert reads(lambda: verify.check_series_match_m2(mem)) == 1


# -- the benchmark ------------------------------------------------------------

def test_the_benchmark_runs_and_checks_old_against_new(tmp_path):
    import bench_shape

    out = io.StringIO()
    assert bench_shape.main(["--small", "--profiles", "old-mac"], out) == 0
    assert "| old-mac |" in out.getvalue()
