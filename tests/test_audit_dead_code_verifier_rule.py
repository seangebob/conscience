"""Findings 28–29: no helpers nothing calls, and one verifier pass rule."""

import dataclasses
import inspect
import subprocess
import sys
from pathlib import Path

from memgraph.ground import checks
from memgraph.signal import frequency

ROOT = Path(__file__).resolve().parents[1]


def test_nothing_unused_is_left():
    import memgraph.ground as ground
    import memgraph.narrate as narrate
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
