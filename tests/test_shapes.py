"""M4.2: changepoints and shapes."""

import sqlite3
from datetime import datetime, timezone

import numpy as np
import pytest

from conscience.resolve.contacts import load_contacts
from conscience.resolve.handles import resolve_handles
from conscience.resolve.people import build_people
from conscience.signal.changepoints import MIN_QUIET, Segment, classify, segments
from conscience.signal.frequency import WEEK, build_series
from conscience.signal.shapes import build_shapes
from tests.fixtures.memdb import add_handle, add_message, memory_db

ADA, BOB, ME = "+16135550123", "+16135550124", "+16135550199"
MONDAY = int(datetime(2024, 1, 1, tzinfo=timezone.utc).timestamp())


def seg(start, end, on):
    return Segment(start, end, 0.5 if on else 0.0, 5.0 if on else 0.0, on)


# --- reading a shape off the on/off pattern --------------------------------------

@pytest.mark.parametrize("segs, shape", [
    ([seg(0, 153, True)], "steady"),
    ([seg(0, 90, True), seg(90, 153, False)], "faded"),
    ([seg(0, 60, False), seg(60, 153, True)], "new"),
    ([seg(0, 40, True), seg(40, 80, False), seg(80, 153, True)], "reawakened"),
    ([seg(0, 10, True), seg(10, 55, False), seg(55, 62, True), seg(62, 107, False),
      seg(107, 114, True), seg(114, 153, False)], "seasonal"),
])
def test_each_pattern_reads_as_its_shape(segs, shape):
    assert classify(segs, 153)[0] == shape


def test_where_a_relationship_is_now_decides_first():
    """It came back once and then went quiet again: that is a fade, and the
    return is in the pattern for anyone who wants the history."""
    segs = [seg(0, 30, True), seg(30, 60, False), seg(60, 90, True), seg(90, 153, False)]
    shape, why = classify(segs, 153)
    assert shape == "faded" and "on-off-on-off" in why


def test_a_short_silence_at_the_end_is_not_a_fade():
    """A quiet month is a quiet month."""
    segs = [seg(0, 153 - (MIN_QUIET - 1), True), seg(153 - (MIN_QUIET - 1), 153, False)]
    assert classify(segs, 153)[0] == "steady"


def test_a_relationship_already_running_when_the_data_begins_is_not_new():
    segs = [seg(0, 3, False), seg(3, 153, True)]
    assert classify(segs, 153)[0] == "steady"


def test_two_bursts_a_year_apart_are_not_yet_a_season():
    """Three years of data allow three seasons. Two could be coincidence."""
    segs = [seg(0, 45, False), seg(45, 52, True), seg(52, 97, False), seg(97, 104, True),
            seg(104, 153, False)]
    assert classify(segs, 153)[0] != "seasonal"


def test_every_why_is_something_a_person_can_check():
    for segs in ([seg(0, 153, True)], [seg(0, 90, True), seg(90, 153, False)]):
        _, why = classify(segs, 153)
        assert why and "(" in why, "names the pattern it came from"


# --- segments ------------------------------------------------------------------

def test_neighbouring_segments_in_the_same_state_merge():
    """A change within "on" is noise at this resolution; only a switch counts."""
    x = np.array([3, 5, 0, 4, 2, 6] + [0] * 20)
    segs = segments(x, [3, 6])
    assert [s.on for s in segs] == [True, False]
    assert (segs[0].start, segs[0].end) == (0, 6)


def test_a_segment_is_read_from_the_raw_counts():
    x = np.array([0, 10, 0, 0, 0, 0, 0, 0])
    only = segments(x, [])[0]
    assert only.active_rate == pytest.approx(1 / 8) and only.rate == pytest.approx(10 / 8)


# --- stored results --------------------------------------------------------------

@pytest.fixture
def mem(tmp_path):
    conn = memory_db(tmp_path / "memory.db")
    add_handle(conn, ME, is_self=1)
    add_handle(conn, ADA)
    add_handle(conn, BOB)
    return conn


def talk(conn, raw, weeks, per_week=4):
    ids = []
    for w in weeks:
        for i in range(per_week):
            ids.append(add_message(conn, sender=raw, counterpart=raw,
                                   ts=MONDAY + w * WEEK + i * 3600))
    return ids


def shaped(conn):
    resolve_handles(conn, default_region="CA")
    load_contacts(conn, [], region="CA")
    build_people(conn)
    build_series(conn)
    return build_shapes(conn)


def row(conn, sql, *args):
    conn.row_factory = sqlite3.Row
    return conn.execute(sql, args).fetchone()


def test_a_relationship_that_stopped_is_dated_and_bracketed(mem):
    """The milestone's bar: a date, and the messages either side of it."""
    ids = talk(mem, ADA, range(30))
    talk(mem, BOB, [100])                         # the corpus goes on without her
    report = shaped(mem)
    stop = row(mem, "SELECT * FROM changepoints WHERE kind = 'stop'")
    assert stop is not None and report["changepoints"] >= 1
    assert abs(stop["week"] - 30) <= 2
    assert stop["last_before"] == ids[-1], "the last thing said before the silence"
    assert stop["first_after"] is None, "nothing since — and nothing invented"
    assert row(mem, "SELECT shape FROM shapes")["shape"] == "faded"


def test_a_return_is_bracketed_on_both_sides(mem):
    before = talk(mem, ADA, range(20))
    after = talk(mem, ADA, range(70, 100))
    talk(mem, BOB, [110])
    shaped(mem)
    start = row(mem, "SELECT * FROM changepoints WHERE kind = 'start' ORDER BY week DESC")
    assert start["last_before"] == before[-1] and start["first_after"] == after[0]


def test_the_unfinished_current_week_is_left_out(mem):
    """The snapshot is taken part-way through a week; counted as a full one it
    would make every relationship drop off at the moment it was measured."""
    talk(mem, ADA, range(40))
    shaped(mem)
    weeks = mem.execute("SELECT count(*) FROM relationship_weeks").fetchone()[0]
    assert row(mem, "SELECT weeks_analysed FROM shapes")["weeks_analysed"] == weeks - 1


def test_a_lost_direction_is_carried_to_the_shape(mem):
    from tests.fixtures.memdb import add_lost_sent
    talk(mem, ADA, range(40))
    add_lost_sent(mem, ts=MONDAY + 3600)
    report = shaped(mem)
    assert row(mem, "SELECT direction_known FROM shapes")["direction_known"] == 0
    assert report["shaped_without_direction"] == 1


def test_rebuilding_replaces_rather_than_accumulates(mem):
    talk(mem, ADA, range(30))
    talk(mem, BOB, [100])
    first = shaped(mem)
    assert build_shapes(mem) == first
    assert mem.execute("SELECT count(*) FROM shapes").fetchone()[0] == first["relationships"]


def test_resolving_again_is_not_blocked_by_the_shapes(mem):
    talk(mem, ADA, range(30))
    shaped(mem)
    resolve_handles(mem, default_region="CA")
    load_contacts(mem, [], region="CA")
    build_people(mem)   # must not raise FOREIGN KEY constraint failed


# --- seasonal: the same weeks every year ----------------------------------------

def year(bursts, weeks=153, width=6, per_week=3):
    x = np.zeros(weeks, dtype=int)
    for start in bursts:
        x[start:start + width:2] = per_week   # sparse within the burst, as real ones are
    return x


def test_the_same_weeks_three_years_running_is_a_season():
    from conscience.signal.changepoints import seasonal_by_year
    assert seasonal_by_year(year([10, 62, 114]))


def test_two_years_is_not_enough_to_call_a_season():
    from conscience.signal.changepoints import seasonal_by_year
    assert seasonal_by_year(year([10, 62])) is None


def test_bursts_at_different_times_of_year_are_not_a_season():
    from conscience.signal.changepoints import seasonal_by_year
    assert seasonal_by_year(year([10, 80, 130])) is None


def test_activity_all_year_round_is_not_a_season_even_if_it_includes_every_summer():
    """Present every year in the same weeks, but present in all the others too."""
    from conscience.signal.changepoints import seasonal_by_year
    x = np.ones(153, dtype=int)
    assert seasonal_by_year(x) is None


# --- the calibration, held to what it measured ----------------------------------

def test_shapes_are_read_correctly_on_series_shaped_like_the_real_ones():
    """The tuning was done on synthetic series with the real data's statistics,
    because tuning on the real relationships would mean reading them. On 500
    held-out series it scored 86% balanced accuracy and never once called a
    relationship seasonal that was not. This keeps it there, on a smaller set
    it has never seen, with room for sampling noise.
    """
    from conscience.signal.changepoints import shape_of
    from tests.fixtures.series import SHAPES, synthetic

    per_shape = 12
    hits, false_seasonal = {s: 0 for s in SHAPES}, 0
    for k, truth in enumerate(SHAPES):
        for i in range(per_shape):
            x, _, _ = synthetic(truth, np.random.default_rng(424_242 + 1000 * k + i))
            got = shape_of(x)[0]
            hits[truth] += got == truth
            false_seasonal += got == "seasonal" and truth != "seasonal"
    balanced = sum(hits.values()) / (per_shape * len(SHAPES))
    assert balanced >= 0.70, {s: f"{n}/{per_shape}" for s, n in hits.items()}
    assert false_seasonal == 0, "seasonal must never be claimed on another shape"


# --- found in the owner's real list ---------------------------------------------

def test_a_short_pause_in_a_busy_relationship_is_not_a_reawakening():
    """A parent texted nearly every week, then an 8-week pause: statistically a
    clear change, and still just a pause. A quiet spell in the middle must last
    as long as one at either end before it counts."""
    x = np.array([3] * 60 + [0] * 8 + [3] * 85)
    segs = segments(x, [60, 68])
    assert [s.on for s in segs] == [True], "the pause is folded into the activity"
    assert classify(segs, len(x), counts=x)[0] == "steady"


def test_a_long_pause_still_is_one():
    x = np.array([3] * 40 + [0] * 30 + [3] * 83)
    segs = segments(x, [40, 70])
    assert [s.on for s in segs] == [True, False, True]
    assert classify(segs, len(x), counts=x)[0] == "reawakened"


def test_a_quiet_stretch_with_a_message_in_it_is_not_called_silent():
    """On the real list, 11 of 17 fades said "silent for N weeks" over a
    stretch that had a message in it."""
    x = np.array([3] * 40 + [0] * 30 + [2] + [0] * 82)
    segs = [Segment(0, 40, 1.0, 3.0, True), Segment(40, 153, 1 / 113, 2 / 113, False)]
    shape, why = classify(segs, len(x), counts=x, label=lambda w: f"W{w}")
    assert shape == "faded" and "silent" not in why
    assert why.startswith("quiet since W40") and "messages in only 1 of them, the last in W70" in why


def test_a_truly_silent_stretch_says_so():
    x = np.array([3] * 40 + [0] * 113)
    segs = [Segment(0, 40, 1.0, 3.0, True), Segment(40, 153, 0.0, 0.0, False)]
    assert classify(segs, len(x), counts=x, label=lambda w: f"W{w}")[1].startswith(
        "silent since W40")


def test_a_relationship_with_earlier_messages_did_not_begin_when_it_took_off():
    x = np.array([0] * 20 + [1] + [0] * 38 + [3] * 94)
    segs = [Segment(0, 59, 1 / 59, 1 / 59, False), Segment(59, 153, 1.0, 3.0, True)]
    shape, why = classify(segs, len(x), counts=x, label=lambda w: f"W{w}")
    assert shape == "new" and why.startswith("took off in W59, after messages in 1 earlier week")


def test_descriptions_carry_dates_not_week_numbers(mem):
    """"Began in week 59 of 152" means nothing to the person reading it."""
    talk(mem, ADA, range(30))
    talk(mem, BOB, [100])
    shaped(mem)
    why = mem.execute("SELECT why FROM shapes").fetchone()[0]
    assert "2024" in why and "week " not in why
