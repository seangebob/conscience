"""A clean process exit cannot establish that the network capture worked."""

import io
import sys

import pytest

from tests.test_netlog import netlog


@pytest.mark.parametrize("collector", ["raise SystemExit(7)", "print('unrecognized capture')"])
def test_a_successful_command_with_no_usable_capture_is_inconclusive(
    tmp_path, monkeypatch, collector,
):
    monkeypatch.setattr(netlog, "NETTOP", [sys.executable, "-c", collector])
    monkeypatch.setattr(netlog, "_ps", lambda: [])
    output = io.StringIO()

    status = netlog.main(
        ["--out", str(tmp_path), "--", sys.executable, "-c", "pass"],
        out=output,
    )

    assert "PASS:" not in output.getvalue()
    assert status != 0
