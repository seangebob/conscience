"""A clean process exit cannot establish that the network capture worked."""

import io
from pathlib import Path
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
    assert not (tmp_path / ".nettop.csv").exists()


def test_a_collector_that_stops_during_the_run_is_inconclusive(tmp_path, monkeypatch, fast):
    dies = _healthy().replace("while True:", "for _ in range(12):")    # about 0.6 s
    monkeypatch.setattr(netlog, "NETTOP", [sys.executable, "-c", dies])
    status, text = run(tmp_path, None, ("-c", "import time; time.sleep(0.8)"))
    assert status == 1 and "stopped by itself during the run (exit 0)" in text
    assert "PASS:" not in text and "INCONCLUSIVE" in text
    assert not (tmp_path / ".nettop.csv").exists()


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


# Finding 6: nettop's raw output covers every app on the machine. It is
# owner-only from its first byte, and however the run ends, nettop is stopped
# and the raw file is gone.

def _alive(pid: int) -> bool:
    import os
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.fixture
def stand_in(tmp_path, monkeypatch, fast):
    """The healthy stand-in nettop, writing its pid to a file: returns that file."""
    pidfile = tmp_path / "collector.pid"
    monkeypatch.setattr(netlog, "NETTOP", [sys.executable, "-c", _healthy(), str(pidfile)])
    return pidfile


def test_the_raw_capture_is_owner_only_from_the_start(tmp_path, stand_in):
    import os
    seen = tmp_path / "mode"
    look = (f"import os, stat; open({str(seen)!r}, 'w').write("
            f"oct(stat.S_IMODE(os.stat({str(tmp_path / '.nettop.csv')!r}).st_mode)))")
    old = os.umask(0)
    try:
        status, _ = run(tmp_path, None, ("-c", look))
    finally:
        os.umask(old)
    assert status == 0 and seen.read_text() == "0o600"
    assert not (tmp_path / ".nettop.csv").exists()


def test_a_command_that_cannot_launch_stops_nettop_and_removes_the_raw_file(tmp_path, monkeypatch,
                                                                            stand_in):
    out = io.StringIO()
    status = netlog.main(["--out", str(tmp_path), "--", str(tmp_path / "no-such-command")], out=out)
    assert status == 127
    assert not _alive(int(stand_in.read_text()))
    assert not (tmp_path / ".nettop.csv").exists()


def test_an_interrupted_run_stops_nettop_and_removes_the_raw_file(tmp_path, monkeypatch, stand_in):
    real = netlog.time.sleep
    monkeypatch.setattr(netlog, "SETTLE", 0.45)         # interrupt here, not at startup

    def interrupt(seconds):
        if seconds == netlog.SETTLE:
            raise KeyboardInterrupt
        real(seconds)

    monkeypatch.setattr(netlog.time, "sleep", interrupt)
    with pytest.raises(KeyboardInterrupt):
        run(tmp_path, None)
    assert not _alive(int(stand_in.read_text()))
    assert not (tmp_path / ".nettop.csv").exists()


def test_sigterm_to_netlog_stops_nettop_and_removes_the_raw_file(tmp_path):
    """End to end, in a process of its own: by default SIGTERM skips all cleanup."""
    import os
    import signal
    import subprocess
    import time
    pidfile = tmp_path / "collector.pid"
    script = (
        "import sys; from pathlib import Path\n"
        f"sys.path.insert(0, {str(Path(netlog.__file__).parent)!r}); import netlog\n"
        f"netlog.NETTOP = [sys.executable, '-c', {_healthy()!r}, {str(pidfile)!r}]\n"
        "netlog.STARTUP = 0.4; netlog._ps = lambda: []\n"
        f"sys.exit(netlog.main(['--out', {str(tmp_path)!r}, '--', sys.executable, '-c',"
        " 'import time; time.sleep(3)']))\n")
    proc = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    deadline = time.time() + 10
    while not (pidfile.exists() and pidfile.read_text()) and time.time() < deadline:
        time.sleep(0.05)
    time.sleep(0.6)                                     # past startup: the command is running
    assert (tmp_path / ".nettop.csv").exists()
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=10) == 128 + signal.SIGTERM
    assert not _alive(int(pidfile.read_text()))
    assert not (tmp_path / ".nettop.csv").exists()


def test_keep_raw_still_keeps_it_owner_only(tmp_path, stand_in):
    import stat
    out = io.StringIO()
    status = netlog.main(["--out", str(tmp_path), "--keep-raw", "--", sys.executable, "-c", "pass"],
                         out=out)
    raw = tmp_path / ".nettop.csv"
    assert status == 0 and raw.exists() and stat.S_IMODE(raw.stat().st_mode) == 0o600
    assert (tmp_path / "summary.txt").exists() and (tmp_path / "connections.csv").exists()


def test_the_caller_s_signal_handlers_are_put_back(tmp_path, stand_in):
    import signal
    before = {n: signal.getsignal(n) for n in (signal.SIGTERM, signal.SIGHUP)}
    status, _ = run(tmp_path, None)
    assert status == 0
    assert {n: signal.getsignal(n) for n in before} == before


def test_samples_from_before_the_run_cannot_vouch_for_it(tmp_path, monkeypatch, fast):
    """Two good samples at startup, then a stall: the run itself was never seen."""
    stalls = _healthy().replace("while True:", "for _ in range(2):") + "\ntime.sleep(60)\n"
    monkeypatch.setattr(netlog, "NETTOP", [sys.executable, "-c", stalls])
    status, text = run(tmp_path, None)
    assert status == 1 and "PASS:" not in text
    assert "no readable sample after the command ended" in text


def test_capture_problem_counts_only_samples_after_the_given_offset():
    from tests.test_netlog import HEADER, row
    sample = (HEADER + "\n" + row("launchd.1") + "\n").encode()
    before = sample * 2
    assert netlog.capture_problem(before + sample, None, after=len(before)) is None
    assert "after the command ended" in netlog.capture_problem(before, None, after=len(before))
    # a sample already being written when the command ended started before it
    assert "after the command ended" in netlog.capture_problem(before + sample, None,
                                                               after=len(before) + 3)


def test_a_late_sample_must_list_a_process_itself():
    """Startup samples supply the processes, then a header after the command
    ended is followed only by rows the parser cannot read: nothing shows nettop
    saw the run, so the capture cannot vouch for it."""
    from tests.test_netlog import HEADER, row
    sample = (HEADER + "\n" + row("launchd.1") + "\n").encode()
    before = sample * 2
    broken = (HEADER + "\n" + "not a row\n" + row("no pid here") + "\n").encode()
    assert "no readable sample after the command ended" in netlog.capture_problem(
        before + broken, None, after=len(before))
    # the process row must sit under the late header, not under an earlier one
    assert "no readable sample after the command ended" in netlog.capture_problem(
        before + broken + sample, None, after=len(before) + len(broken) + 1)
    assert netlog.capture_problem(before + broken + sample, None, after=len(before)) is None


def test_a_capture_whose_output_broke_after_startup_is_inconclusive(tmp_path, monkeypatch, fast):
    """Two good samples at startup, then only headers over unreadable rows."""
    from tests.test_netlog import HEADER
    breaks = (_healthy().replace("while True:", "for _ in range(2):")
              + f"\nwhile True:\n    print({HEADER!r}); print('garbage,,,', flush=True)"
              "\n    time.sleep(0.05)\n")
    monkeypatch.setattr(netlog, "NETTOP", [sys.executable, "-c", breaks])
    status, text = run(tmp_path, None)
    assert status == 1 and "PASS:" not in text
    assert "no readable sample after the command ended" in text


def test_a_second_run_in_the_same_folder_is_refused_and_touches_nothing(tmp_path, stand_in, capfd):
    """Two runs sharing --out would delete each other's raw capture and
    overwrite each other's summaries: while one runs, the folder is its own."""
    import subprocess
    import time
    script = (
        "import sys\n"
        f"sys.path.insert(0, {str(Path(netlog.__file__).parent)!r}); import netlog\n"
        f"netlog.NETTOP = [sys.executable, '-c', {_healthy()!r}]\n"
        "netlog.STARTUP = 0.4; netlog.SETTLE = 0.4; netlog._ps = lambda: []\n"
        f"sys.exit(netlog.main(['--out', {str(tmp_path)!r}, '--', sys.executable, '-c',"
        " 'import time; time.sleep(1.5)']))\n")
    first = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True)
    deadline = time.time() + 10
    while not (tmp_path / ".nettop.csv").exists() and time.time() < deadline:
        time.sleep(0.05)
    assert (tmp_path / ".nettop.csv").exists()
    status = netlog.main(["--out", str(tmp_path), "--", sys.executable, "-c", "pass"],
                         out=io.StringIO())
    assert status == 2 and "another netlog run is using" in capfd.readouterr().err
    assert (tmp_path / ".nettop.csv").exists()          # the first run's capture, untouched
    assert not stand_in.exists()                        # this run started no collector
    output, _ = first.communicate(timeout=20)
    assert first.returncode == 0 and "PASS:" in output
    # and once the first is done, the folder is free again
    assert netlog.main(["--out", str(tmp_path), "--", sys.executable, "-c", "pass"],
                       out=io.StringIO()) == 0
    held = netlog._lock(tmp_path)                       # ...and free after a run in this process
    assert held is not None
    import os
    os.close(held)


# A watched command with a child of its own: writes "command_pid child_pid" to
# argv[1], then waits. Cancelling netlog must stop both: nothing the run
# started may go on unwatched.
FAMILY = """
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
open(sys.argv[1], "w").write(f"{__import__('os').getpid()} {child.pid}")
time.sleep(60)
"""


def _gone(*pids, within=5.0):
    import time
    deadline = time.time() + within
    while any(_alive(p) for p in pids) and time.time() < deadline:
        time.sleep(0.05)
    return not any(_alive(p) for p in pids)


def _family_pids(path, within=10.0):
    import time
    deadline = time.time() + within
    while not (path.exists() and path.read_text()) and time.time() < deadline:
        time.sleep(0.05)
    return [int(p) for p in path.read_text().split()]


def test_sigterm_stops_the_watched_command_and_its_children(tmp_path):
    import signal
    import subprocess
    family = tmp_path / "family"
    script = (
        "import sys\n"
        f"sys.path.insert(0, {str(Path(netlog.__file__).parent)!r}); import netlog\n"
        f"netlog.NETTOP = [sys.executable, '-c', {_healthy()!r}]\n"
        "netlog.STARTUP = 0.4; netlog._ps = lambda: []\n"
        f"sys.exit(netlog.main(['--out', {str(tmp_path)!r}, '--', sys.executable, '-c',"
        f" {FAMILY!r}, {str(family)!r}]))\n")
    proc = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    command, child = _family_pids(family)
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=15) == 128 + signal.SIGTERM
    assert _gone(command, child), "the watched command went on without netlog"


def test_ctrl_c_stops_the_watched_command_and_its_children(tmp_path, monkeypatch, stand_in):
    family = tmp_path / "family"

    def interrupted(pid):
        _family_pids(family)                            # the command is up, child and all
        raise KeyboardInterrupt

    monkeypatch.setattr(netlog, "Watch", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run(tmp_path, None, ("-c", FAMILY, str(family)))
    command, child = _family_pids(family)
    assert not _alive(command)                          # stopped and reaped by netlog
    assert _gone(child)


# The command starts a child in its group, writes both pids, and exits at
# once: the child is left in the group after the leader is gone.
LEADER_EXITS = """
import os, subprocess, sys
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
open(sys.argv[1], "w").write(f"{os.getpid()} {child.pid}")
"""


def test_sigterm_after_the_command_ended_still_stops_what_it_left_running(tmp_path):
    """Cancelled while netlog lets the last sample land: the command has exited
    and been reaped, but its child is still in its group and must be stopped."""
    import os
    import signal
    import subprocess
    family = tmp_path / "family"
    script = (
        "import sys\n"
        f"sys.path.insert(0, {str(Path(netlog.__file__).parent)!r}); import netlog\n"
        f"netlog.NETTOP = [sys.executable, '-c', {_healthy()!r}]\n"
        "netlog.STARTUP = 0.4; netlog.SETTLE = 30; netlog._ps = lambda: []\n"
        f"sys.exit(netlog.main(['--out', {str(tmp_path)!r}, '--', sys.executable, '-c',"
        f" {LEADER_EXITS!r}, {str(family)!r}]))\n")
    proc = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    command, child = _family_pids(family)
    try:
        assert _gone(command, within=10)                # exited and reaped: netlog is settling
        assert _alive(child)
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=15) == 128 + signal.SIGTERM
        assert _gone(child), "the command's child went on without netlog"
    finally:
        if _alive(child):
            os.kill(child, signal.SIGKILL)


def test_a_child_that_ignores_sigterm_is_killed_after_the_grace(tmp_path, monkeypatch, stand_in):
    import time
    monkeypatch.setattr(netlog, "GRACE", 0.5)
    stubborn = FAMILY.replace(
        '"import time; time.sleep(60)"',
        '"import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"')
    family = tmp_path / "family"

    def interrupted(pid):
        _family_pids(family)
        time.sleep(0.3)                                 # the child has set SIG_IGN by now
        raise KeyboardInterrupt

    monkeypatch.setattr(netlog, "Watch", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run(tmp_path, None, ("-c", stubborn, str(family)))
    command, child = _family_pids(family)
    assert not _alive(command) and _gone(child, within=3)


def test_ctrl_c_stops_the_control_too(tmp_path, monkeypatch, stand_in):
    """A real Ctrl-C (SIGINT) while netlog waits on the command, control running."""
    import os
    import signal
    import subprocess
    import threading
    controls = []

    def control():
        controls.append(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]))
        return controls[-1]

    monkeypatch.setattr(netlog, "_control", control)
    threading.Timer(1.0, os.kill, (os.getpid(), signal.SIGINT)).start()
    out = io.StringIO()
    with pytest.raises(KeyboardInterrupt):
        netlog.main(["--out", str(tmp_path), "--control", "--", sys.executable, "-c",
                     "import time; time.sleep(60)"], out=out)
    assert controls and not _alive(controls[0].pid)


def test_a_group_of_only_zombies_counts_as_gone():
    """macOS answers EPERM, not ESRCH, for a group whose members are all dead
    but not yet reaped: that must not stop the cleanup with an error."""
    import os
    import signal
    import subprocess
    import time
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], process_group=0)
    time.sleep(0.2)
    os.killpg(p.pid, signal.SIGTERM)
    time.sleep(0.3)                                     # dead, not reaped
    assert netlog._signal_group(p.pid, 0) is False
    p.wait()
    assert netlog._signal_group(p.pid, 0) is False      # and once reaped


def test_a_command_that_left_its_group_is_still_stopped():
    """A command can leave the group netlog signals by joining another in its
    session (here its parent's). It is still netlog's child, so it is stopped
    directly rather than waited on forever."""
    import os
    import subprocess
    import time
    p = subprocess.Popen([sys.executable, "-c", "import os, time;"
                          " os.setpgid(0, os.getpgid(os.getppid())); time.sleep(60)"],
                         process_group=0)
    time.sleep(0.3)
    assert os.getpgid(p.pid) != p.pid                   # it really left
    started = time.monotonic()
    netlog._stop_group(p)
    assert p.returncode is not None and time.monotonic() - started < netlog.GRACE + 1


def _opened_raw(monkeypatch):
    """Record (fd, dev, ino) of every open of the raw capture."""
    import os
    opened, real_open = [], os.open

    def record(path, flags, *args, **kwargs):
        fd = real_open(path, flags, *args, **kwargs)
        if str(path).endswith(".nettop.csv"):
            st = os.fstat(fd)
            opened.append((fd, st.st_dev, st.st_ino))
        return fd

    monkeypatch.setattr(os, "open", record)
    return opened


def _still_open(opened):
    import os
    left = []
    for fd, dev, ino in opened:
        try:
            st = os.fstat(fd)
        except OSError:
            continue
        if (st.st_dev, st.st_ino) == (dev, ino):
            left.append(fd)
    return left


@pytest.mark.parametrize("late", [False, True])
def test_a_raw_file_that_cannot_be_wrapped_is_closed_once_and_removed(tmp_path, monkeypatch,
                                                                       stand_in, late):
    """fdopen() can fail before it owns the descriptor or after (having closed
    it): either way the raw file goes, the descriptor is closed exactly once,
    and the real error comes through."""
    import io as _io
    import os
    opened = _opened_raw(monkeypatch)

    def failing(fd, mode="r", *args, closefd=True, **kwargs):
        if late:
            _io.open(fd, mode, closefd=closefd).close()
        raise MemoryError("no room for the file object")

    monkeypatch.setattr(os, "fdopen", failing)
    with pytest.raises(MemoryError, match="no room"):
        run(tmp_path, None)
    assert opened and _still_open(opened) == []
    assert not (tmp_path / ".nettop.csv").exists()
    assert not stand_in.exists()                        # nettop never started


def test_a_raw_file_left_by_an_earlier_run_is_replaced_not_followed(tmp_path, stand_in):
    """--keep-raw, or a run killed with SIGKILL, leaves .nettop.csv behind; the
    next run in the folder starts a fresh one (and never writes through a link)."""
    elsewhere = tmp_path / "elsewhere.csv"
    elsewhere.write_text("unrelated")
    (tmp_path / ".nettop.csv").symlink_to(elsewhere)
    status, text = run(tmp_path, None)
    assert status == 0 and "PASS:" in text
    assert elsewhere.read_text() == "unrelated"
    assert not (tmp_path / ".nettop.csv").exists()
