"""Findings 28–29: one verifier pass rule, and no helpers nothing calls.

The rule — held-out agreement reaches the bar, beats calling everything
supported, and was tested on some sentence the owner said is shown — used to be written three times: in calibration's Fit, in the
examples' verifier_passes(), and in the report. Now each asks checks.meets_bar.
"""

import dataclasses
import inspect
import itertools
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from conscience.ground import calibrate, checks
from conscience.signal import frequency
from tests.test_ground import report_with

ROOT = Path(__file__).resolve().parents[1]
GRID = [0.0, 0.5, 0.8, 0.849999, 0.85, 0.850001, 0.88, 0.9, 0.95, 1.0]


def a_fit(agreement, baseline):
    return calibrate.Fit(0.3, 40, 40, agreement, (0.7, 0.95), None, 0.5, 0.5, (0, 4), (1, 36), baseline)


def passes(*rows):
    """verifier_passes on a ground_runs table holding `rows`, (calibrated, agreement, baseline)."""
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.execute("CREATE TABLE ground_runs (calibrated, agreement, baseline)")
        conn.executemany("INSERT INTO ground_runs VALUES (?, ?, ?)", rows)
        return checks.verifier_passes(conn)


def reported_pass(agreement, baseline):
    text = checks.format_report(report_with(agreement=agreement, baseline=baseline))
    assert ("meets the 85% bar" in text) != ("BELOW the 85% bar" in text)
    return "meets the 85% bar" in text


@pytest.mark.parametrize("agreement, baseline", list(itertools.product(GRID, GRID)))
def test_calibration_reports_and_examples_give_one_answer(agreement, baseline):
    rule = agreement >= 0.85 and agreement > baseline and baseline > 0
    assert checks.meets_bar(agreement, baseline) is rule
    assert a_fit(agreement, baseline).meets_bar is rule
    assert passes((1, agreement, baseline)) is rule
    assert reported_pass(agreement, baseline) is rule


def test_every_caller_asks_the_one_rule(monkeypatch):
    """Change the rule in its one place and all three follow."""
    asked = []
    monkeypatch.setattr(checks, "meets_bar", lambda a, b: asked.append((a, b)) or True)
    assert a_fit(0.1, 0.9).meets_bar is True
    assert passes((1, 0.2, 0.9)) is True
    assert "meets the 85% bar" in checks.format_report(report_with(agreement=0.3, baseline=0.9))
    assert asked == [(0.1, 0.9), (0.2, 0.9), (0.3, 0.9)]


def test_uncalibrated_or_no_run_is_neither_pass_nor_fail():
    assert passes((0, 0.99, 0.1)) is None
    assert passes() is None
    assert passes((1, 0.99, 0.1), (1, 0.5, 0.1)) is False           # the latest run decides


def test_the_bar_is_still_where_calibration_names_it():
    assert calibrate.BAR == checks.BAR == 0.85


def test_nothing_unused_is_left():
    import conscience.ground as ground
    import conscience.narrate as narrate
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import netlog
    finally:
        sys.path.pop(0)
    assert not hasattr(ground, "drop_ground") and not hasattr(narrate, "drop_narrate")
    assert ground.GROUND_OBJECTS and narrate.NARRATE_OBJECTS          # still used by derived.py
    assert not hasattr(checks, "VERDICTS") and not hasattr(checks, "JUDGE_ANSWERS")
    assert "names" not in {f.name for f in dataclasses.fields(netlog.Watch)}
    assert list(inspect.signature(frequency.exclusion).parameters) == ["messages", "active_weeks"]
    snapshot = (ROOT / "scripts" / "snapshot.sh").read_text()
    assert "ROOT" not in snapshot
    subprocess.run(["bash", "-n", str(ROOT / "scripts" / "snapshot.sh")], check=True)
