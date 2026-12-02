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


# A stand-in for nettop that works: a sample every 50 ms (a header, then one
# process holding a loopback connection) until it is stopped. With argv[1] it
# first writes its own pid there.
HEALTHY = """
import sys, time
from pathlib import Path
if len(sys.argv) > 1:
    import os; Path(sys.argv[1]).write_text(str(os.getpid()))
while True:
    print({netlog_header!r}); print({process_row!r}); print({socket_row!r}, flush=True)
    time.sleep(0.05)
"""


def _healthy():
    from tests.test_netlog import HEADER, row
    return HEALTHY.format(netlog_header=HEADER, process_row=row("launchd.1"),
                          socket_row=row("tcp4 127.0.0.1:1<->127.0.0.1:2", "lo0", "Established",
                                         "1", "1", "so"))


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(netlog, "STARTUP", 0.4)
    monkeypatch.setattr(netlog, "SETTLE", 0.4)
    monkeypatch.setattr(netlog, "_ps", lambda: [])


def run(tmp_path, collector, command=("-c", "pass")):
    out = io.StringIO()
    status = netlog.main(["--out", str(tmp_path), "--", sys.executable, *command], out=out)
    return status, out.getvalue()


def test_a_healthy_quiet_capture_passes(tmp_path, monkeypatch, fast):
    monkeypatch.setattr(netlog, "NETTOP", [sys.executable, "-c", _healthy()])
    status, text = run(tmp_path, None)
    assert status == 0 and "PASS:" in text and "capture                 usable" in text


def test_a_collector_that_cannot_start_runs_nothing(tmp_path, monkeypatch, fast):
    monkeypatch.setattr(netlog, "NETTOP", [str(tmp_path / "no-such-nettop")])
    marker = tmp_path / "ran"
    status, text = run(tmp_path, None, ("-c", f"open({str(marker)!r}, 'w')"))
    assert status == 1 and "INCONCLUSIVE" in text and "could not start" in text
    assert not marker.exists() and not (tmp_path / ".nettop.csv").exists()


def test_a_collector_that_stops_before_the_run_runs_nothing(tmp_path, monkeypatch, fast):
    monkeypatch.setattr(netlog, "NETTOP", [sys.executable, "-c", "raise SystemExit(7)"])
    marker = tmp_path / "ran"
    status, text = run(tmp_path, None, ("-c", f"open({str(marker)!r}, 'w')"))
    assert status == 1 and "stopped before the run began (exit 7)" in text and not marker.exists()


def test_a_collector_that_stops_during_the_run_is_inconclusive(tmp_path, monkeypatch, fast):
    dies = _healthy().replace("while True:", "for _ in range(12):")    # about 0.6 s
    monkeypatch.setattr(netlog, "NETTOP", [sys.executable, "-c", dies])
    status, text = run(tmp_path, None, ("-c", "import time; time.sleep(0.8)"))
    assert status == 1 and "stopped by itself during the run (exit 0)" in text
    assert "PASS:" not in text and "INCONCLUSIVE" in text


def test_a_running_collector_with_unreadable_output_is_inconclusive(tmp_path, monkeypatch, fast):
    garbage = "import time\nwhile True:\n    print('unrecognized capture', flush=True); time.sleep(0.05)"
    monkeypatch.setattr(netlog, "NETTOP", [sys.executable, "-c", garbage])
    status, text = run(tmp_path, None)
    assert status == 1 and "0 readable sample(s)" in text and "PASS:" not in text


def test_the_command_s_own_failure_still_wins(tmp_path, monkeypatch, fast):
    garbage = "import time\nwhile True:\n    print('x', flush=True); time.sleep(0.05)"
    monkeypatch.setattr(netlog, "NETTOP", [sys.executable, "-c", garbage])
    status, text = run(tmp_path, None, ("-c", "raise SystemExit(3)"))
    assert status == 3 and "INCONCLUSIVE" in text


def test_capture_problem_needs_samples_with_the_parsed_columns_and_a_process():
    from tests.test_netlog import HEADER, log, row
    two = log(row("launchd.1")) + HEADER + "\n" + row("launchd.1") + "\n"
    assert netlog.capture_problem(two, None) is None
    assert "1 readable" in netlog.capture_problem(log(row("launchd.1")), None)
    assert "no process" in netlog.capture_problem(HEADER + "\n" + HEADER + "\n", None)
    other = "time,,something,else\n" * 3 + row("launchd.1") + "\n"
    assert "0 readable" in netlog.capture_problem(other, None)
    assert "exit 9" in netlog.capture_problem(two, 9)


def test_an_outside_connection_in_a_broken_capture_still_fails():
    from tests.test_netlog import sock, watch
    s = netlog.summarize([sock(100, "20.1.2.3:443")], watch(), capture="nettop stopped")
    assert netlog.failed(s) and "FAIL: the run reached another machine." in netlog.format_summary(s, ["x"])
