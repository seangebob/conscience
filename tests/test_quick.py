"""The quick set (`uv run pytest -m quick`) names real tests, so it cannot quietly shrink."""

import importlib
from pathlib import Path

from tests.conftest import QUICK

HERE = Path(__file__).parent


def test_every_quick_test_exists(request):
    assert request.node.get_closest_marker("quick"), "conftest's hook no longer marks the quick set"
    missing = []
    for filename, names in QUICK.items():
        assert (HERE / filename).exists(), filename
        module = importlib.import_module(f"tests.{filename[:-3]}")
        missing += [f"{filename}::{n}" for n in names if not callable(getattr(module, n, None))]
    assert missing == []
    assert sum(len(n) for n in QUICK.values()) >= 60
