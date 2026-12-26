# Checks from the operating system's side (nettop and lsof) that a run connects only to this Mac.
# INCONCLUSIVE, never PASS, if the capture failed.

import argparse
import csv
import fcntl
import io
import os
import re
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from ipaddress import IPv6Address
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = Path.home() / "Library" / "Caches" / "conscience" / "netlog"
CONTROL_HOST = "192.0.2.1"      # TEST-NET-1 (RFC 5737): documentation only, never routed
MODEL_PORT = "11434"
NETTOP = ["nettop", "-L", "0", "-s", "1", "-n", "-x", "-j", "epid"]
KINDS = {"so": "socket", "ch": "channel"}
STARTUP = 1.5                   # seconds for nettop's first sample, before the run starts
SETTLE = 2.5                    # seconds for its last one, after the run ends
MIN_SAMPLES = 2                 # a usable capture has at least this many readable samples
NEEDED = {"interface", "state", "bytes_in", "bytes_out"}   # columns parse() reads
GRACE = 5.0                     # seconds a cancelled command gets between SIGTERM and SIGKILL

_PROCESS = re.compile(r"^(?P<name>.+)\.(?P<pid>\d+)$")
_SOCKET = re.compile(r"^(?P<proto>(?:tcp|udp|quic)[46])\s+(?P<local>\S+)<->(?P<remote>\S+)$")


@dataclass
class Socket:
    pid: int
    process: str
    proto: str
    local: str
    remote: str
    interface: str
    state: str
    bytes_in: int
    bytes_out: int
    kind: str = ""              # socket, channel (Apple's user-space networking), or as nettop said
    epid: int | None = None     # the process it was made on behalf of, when not its owner


@dataclass
class Watch:
    """The PIDs that belong to the run, found while it runs, and what lsof saw them hold."""
    root: int
    pids: set[int] = field(default_factory=set)
    model: set[int] = field(default_factory=set)
    held: set[tuple[int, str, str]] = field(default_factory=set)   # (pid, name, "local->remote")


def split_endpoint(endpoint: str, proto: str) -> tuple[str, str]:
    """'127.0.0.1:11434', or for IPv6 '::1.11434' (nettop) or '[::1]:11434' (lsof) -> (host, port)."""
    if endpoint.startswith("["):
        host, _, port = endpoint[1:].partition("]:")
        return host, port
    sep = "." if proto.endswith("6") else ":"
    host, _, port = endpoint.rpartition(sep)
    return (host, port) if host else (endpoint, "")


def is_local(host: str, interface: str = "") -> bool:
    # Whether a far end is this Mac. A link-local address (fe80::) counts only on lo0: other
    # machines have them too.
    host, _, zone = host.lower().partition("%")
    if interface == "lo0" or zone == "lo0" or host in ("*", "", "localhost", "::1", "::"):
        return True
    return host.startswith(("127.", "::ffff:127."))


def outside(s: Socket) -> bool:
    """A connection whose far end is another machine. A listening socket has no far end."""
    host, _ = split_endpoint(s.remote, s.proto)
    return not is_local(host, s.interface)


def _int(value: str) -> int:
    return int(value) if value.isdigit() else 0


def parse(text: str) -> list[Socket]:
    # nettop -L CSV: a process row, then its connections. An unreadable row ends the group, so
    # nothing is credited to the wrong process.
    rows, current, column = [], None, {}
    for row in csv.reader(io.StringIO(text)):
        if row and row[0] == "time":
            column = {name: i for i, name in enumerate(row) if name}
            current = None
            continue
        row += [""] * (max(column.values(), default=5) + 1 - len(row))
        label = row[1].strip() if len(row) > 1 else ""
        found = _SOCKET.match(label)
        if found:
            if current:
                arch = row[column["arch"]] if "arch" in column else ""
                epid = row[column["epid"]] if "epid" in column else ""
                rows.append(Socket(
                    current[0], current[1], found["proto"], found["local"], found["remote"],
                    row[2], row[3], _int(row[4]), _int(row[5]), KINDS.get(arch, arch),
                    int(epid) if epid.isdigit() and int(epid) != current[0] else None))
            continue
        proc = _PROCESS.match(label)
        current = (int(proc["pid"]), proc["name"]) if proc else None
    votes: dict[tuple, dict[tuple, int]] = {}
    for s in rows:
        owners = votes.setdefault((s.proto, s.local, s.remote), {})
        owners[(s.pid, s.process)] = owners.get((s.pid, s.process), 0) + 1
    # A listening or unconnected socket ("*:*") is not unique: each keeps its own process.
    return [s for s in rows if "*" in s.local + s.remote
            or max(votes[(s.proto, s.local, s.remote)].items(), key=lambda kv: kv[1])[0]
            == (s.pid, s.process)]


def descendants(table: list[tuple[int, int, str]], root: int) -> dict[int, str]:
    """Every process under `root` (itself included), from (pid, ppid, command) rows."""
    children: dict[int, list[int]] = {}
    names = {}
    for pid, ppid, command in table:
        children.setdefault(ppid, []).append(pid)
        names[pid] = command
    found, todo = {}, [root]
    while todo:
        pid = todo.pop()
        if pid in found or pid not in names:
            continue
        found[pid] = names[pid]
        todo.extend(children.get(pid, []))
    return found


def _ps() -> list[tuple[int, int, str]]:
    rows = []
    for line in subprocess.run(["ps", "-axo", "pid=,ppid=,comm="], capture_output=True,
                               text=True).stdout.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3:
            rows.append((int(parts[0]), int(parts[1]), parts[2]))
    return rows


def _lsof(pids) -> set[tuple[int, str, str]]:
    """The internet sockets these processes hold open right now, from their own file tables."""
    if not pids:
        return set()
    lines = subprocess.run(["lsof", "-a", "-p", ",".join(map(str, sorted(pids))), "-i", "-n", "-P"],
                           capture_output=True, text=True).stdout.splitlines()[1:]
    return parse_lsof(lines)


def parse_lsof(lines: list[str]) -> set[tuple[int, str, str]]:
    held = set()
    for line in lines:
        parts = line.split()
        if len(parts) >= 9 and parts[1].isdigit():
            held.add((int(parts[1]), parts[0], parts[8]))
    return held


def held_outside(held: set[tuple[int, str, str]]) -> list[str]:
    # lsof's connections to another machine. It drops the %lo0 zone, so link-local counts as local
    # only from an address to itself.
    away = []
    for pid, name, connection in sorted(held):
        if "->" not in connection:
            continue
        mine, theirs = (split_endpoint(end, "tcp4")[0] for end in connection.split("->", 1))
        if not is_local(theirs) and not _to_itself(mine, theirs):
            away.append(f"{name}.{pid} {connection}")
    return away


def _to_itself(mine: str, theirs: str) -> bool:
    """Both ends are the same IPv6 link-local address: this Mac talking to itself."""
    try:
        mine, theirs = (IPv6Address(h.partition("%")[0]) for h in (mine, theirs))
    except ValueError:
        return False
    return mine == theirs and theirs.is_link_local


def _follow(watch: Watch, done: threading.Event, every: float = 0.05) -> None:
    """Note every process under the run, and the model server's, until it ends."""
    while not done.is_set():
        table = _ps()
        found = descendants(table, watch.root)
        watch.pids |= found.keys()
        for pid, _, command in table:
            if "ollama" in command.lower():
                watch.model.add(pid)
        watch.held |= _lsof(found.keys() | watch.model)
        done.wait(every)


def capture_problem(raw: bytes | str, stopped: int | None, after: int = 0) -> str | None:
    # Why this capture cannot vouch for a run, or None. It needs enough readable samples, one of
    # them after the command ended.
    if stopped is not None:
        return f"nettop stopped by itself during the run (exit {stopped})"
    if isinstance(raw, str):
        raw = raw.encode()
    samples = processes = late = 0
    readable = this_late = False
    offset = 0
    for line in raw.splitlines(keepends=True):
        starts, offset = offset, offset + len(line)
        row = next(csv.reader([line.decode(errors="replace")]), [])
        if row and row[0] == "time":
            readable = NEEDED <= set(row)
            samples += readable
            this_late = readable and starts >= after
        elif readable and len(row) > 1 and _PROCESS.match(row[1].strip()):
            processes += 1
            late += this_late
    if samples < MIN_SAMPLES:
        return (f"nettop's output held {samples} readable sample(s); at least {MIN_SAMPLES}"
                " are needed")
    if not processes:
        return "nettop's output listed no process at all"
    if not late:
        return ("nettop wrote no readable sample after the command ended (a header with a"
                " process listed under it): it stalled or its output broke, so it did not"
                " watch the run")
    return None


def kept(sockets: list[Socket], watch: Watch, control: int | None = None) -> list[Socket]:
    """The run's connections: its processes', the model server's, and any made on their behalf."""
    ours = watch.pids | watch.model
    return [s for s in sockets if s.pid in ours or s.epid in ours or (control and s.pid == control)]


def summarize(sockets: list[Socket], watch: Watch, control: int | None = None,
              capture: str | None = None) -> dict:
    ours = watch.pids | watch.model
    run = [s for s in sockets if s.pid in ours or s.epid in ours]
    away = [s for s in run if outside(s)]
    to_model = [s for s in run if s.pid in watch.pids
                and split_endpoint(s.remote, s.proto)[1] == MODEL_PORT]
    caught = [s for s in sockets if control and s.pid == control and outside(s)]
    return {
        "processes": len({s.pid for s in run}),
        "sockets": len({(s.pid, s.proto, s.local, s.remote) for s in run}),
        "channels": len({(s.pid, s.proto, s.local, s.remote) for s in run if s.kind == "channel"}),
        "outside": sorted({f"{s.process}.{s.pid} {s.proto} {s.remote} ({s.interface or '-'},"
                           f" {s.kind or '?'}"
                           + (f", on behalf of {s.epid}" if s.epid else "") + ")" for s in away}),
        "held": len(watch.held),
        "held_outside": held_outside(watch.held),
        "model_connections": len({(s.pid, s.local) for s in to_model}),
        "control": None if control is None else bool(caught),
        "watched": len(ours),
        "capture": capture,             # why the capture is unusable, or None
    }


def failed(s: dict) -> bool:
    return (bool(s["outside"] or s["held_outside"]) or s["control"] is False
            or s.get("capture") is not None)


def format_summary(s: dict, command: list[str]) -> str:
    lines = [f"command                 {' '.join(command)}",
             "capture                 " + ("usable" if s.get("capture") is None
                                           else f"UNUSABLE — {s['capture']}"),
             f"processes watched       {s['watched']:>5}   the run's own, and the model server's",
             "",
             "nettop: every connection, sockets and Apple's user-space channels alike",
             f"  connections seen      {s['sockets']:>5}   in {s['processes']} process(es);"
             f" {s['channels']} of them channels",
             f"  to the local model    {s['model_connections']:>5}   to 127.0.0.1:{MODEL_PORT}",
             f"  to another machine    {len(s['outside']):>5}"]
    lines += [f"    {o}" for o in s["outside"]]
    lines += ["lsof: the sockets in the run's own file tables, many times a second",
              f"  sockets held          {s['held']:>5}",
              f"  to another machine    {len(s['held_outside']):>5}"]
    lines += [f"    {o}" for o in s["held_outside"]]
    if s["control"] is not None:
        lines.append(f"control                 {'caught' if s['control'] else 'MISSED'}"
                     f" — a deliberate attempt to reach {CONTROL_HOST}, outside the run")
    lines.append("")
    if s["outside"] or s["held_outside"]:
        lines.append("FAIL: the run reached another machine.")
    elif s.get("capture") is not None:
        lines.append("INCONCLUSIVE: the capture did not work, so it cannot vouch for the run.")
    elif s["control"] is False:
        lines.append("INCONCLUSIVE: the log missed the deliberate outside attempt, so it cannot"
                     " vouch for the run.")
    else:
        lines.append("PASS: every connection the run made stayed on this machine.")
        if not s["model_connections"]:
            lines.append("  (no connection to the model was seen: either it was not running, or"
                         " the log missed short connections — run with the model, or --control)")
    return "\n".join(lines)


def _control() -> subprocess.Popen:
    return subprocess.Popen(["nc", "-z", "-w", "2", CONTROL_HOST, "9"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _stop(process: subprocess.Popen | None) -> None:
    """Stop and reap a child, if it is still running: politely, then not."""
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def _signal_group(group: int, number: int) -> bool:
    # Signal a process group; False if nothing is left. macOS answers EPERM when only zombies
    # remain.
    try:
        os.killpg(group, number)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def _stop_group(process: subprocess.Popen | None) -> None:
    # Stop a command and everything it started: SIGTERM, then SIGKILL. Signals the group even if the
    # command has exited.
    if process is None:
        return
    group = process.pid
    if _signal_group(group, signal.SIGTERM):
        deadline = time.monotonic() + GRACE
        while time.monotonic() < deadline:
            process.poll()                            # reap it, so it leaves the group
            if not _signal_group(group, 0):
                break                                 # the whole group is gone
            time.sleep(0.05)
        else:
            _signal_group(group, signal.SIGKILL)
    if process.poll() is None:
        process.kill()                                # ours, whatever the group said
    process.wait()


def _exit_on_signals() -> dict:
    # Turn SIGTERM and SIGHUP into exceptions so cleanup runs. Main thread only.
    if threading.current_thread() is not threading.main_thread():
        return {}

    def leave(number, _frame):
        raise SystemExit(128 + number)

    return {number: signal.signal(number, leave) for number in (signal.SIGTERM, signal.SIGHUP)}


def _restore(previous: dict) -> None:
    for number, handler in previous.items():
        signal.signal(number, handler)


def _not_run(folder: Path, out, why: str) -> int:
    text = (f"capture                 UNUSABLE — {why}\n\n"
            "INCONCLUSIVE: there is no capture to vouch for a run, so the command was not run.")
    (folder / "summary.txt").write_text(text + "\n")
    print(text, file=out)
    return 1


def main(argv=None, out=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command = argv[argv.index("--") + 1:] if "--" in argv else None
    parser = argparse.ArgumentParser(description="Proof from the operating system that a run talks to nothing but this Mac.")
    parser.add_argument("--control", action="store_true",
                        help=f"also attempt {CONTROL_HOST}, to show the log catches it")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--keep-raw", action="store_true", help=argparse.SUPPRESS)  # debugging
    args = parser.parse_args(argv[:argv.index("--")] if "--" in argv else argv)
    out = out or sys.stdout
    folder = args.out or OUT / datetime.now().strftime("%Y-%m-%dT%H-%M-%S")
    folder.mkdir(parents=True, exist_ok=True)
    if command is None:
        demo = Path.home() / "Library" / "Application Support" / "conscience-demo"
        command = [sys.executable, str(ROOT / "scripts" / "demo.py"), "--dir", str(demo)]
    lock = _lock(folder)
    if lock is None:
        print(f"netlog: another netlog run is using {folder}; give this one its own --out",
              file=sys.stderr)
        return 2
    try:
        return _watch(args, folder, command, out)
    finally:
        os.close(lock)                                # the system would on exit, too


def _lock(folder: Path) -> int | None:
    # Hold the output folder, or None if another run has it: two runs would delete each other's
    # files.
    fd = os.open(folder / ".netlog.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


def _watch(args, folder: Path, command: list[str], out) -> int:
    raw = folder / ".nettop.csv"                      # every app's connections: deleted below
    logger = control = run = fd = None
    finished = False
    done = threading.Event()
    signals = _exit_on_signals()
    try:                                              # cleanup covers the file from its creation
        raw.unlink(missing_ok=True)
        fd = os.open(raw, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", closefd=False) as sink:   # never owns fd: closed once, below
            try:
                logger = subprocess.Popen(NETTOP, stdout=sink, stderr=subprocess.DEVNULL)
            except OSError as error:
                return _not_run(folder, out, f"nettop could not start ({error.strerror or error})")
            time.sleep(STARTUP)                       # a first sample before the run starts
            if logger.poll() is not None:
                return _not_run(folder, out, f"nettop stopped before the run began"
                                             f" (exit {logger.returncode})")
            try:
                run = subprocess.Popen(command, stdout=sys.stderr, stderr=sys.stderr,
                                       process_group=0)   # one group: stopped as one
            except OSError as error:
                print(f"netlog: could not run {command[0]}: {error.strerror or error}",
                      file=sys.stderr)
                return 127
            watch = Watch(run.pid)
            follower = threading.Thread(target=_follow, args=(watch, done), daemon=True)
            follower.start()
            control = _control() if args.control else None
            code = run.wait()
            if control:
                control.wait()
            ended = os.fstat(fd).st_size              # samples from here on saw the whole run
            time.sleep(SETTLE)                        # let the last sample land
            stopped = logger.poll()                   # None: still running, as it should be
            done.set()
            follower.join()
            _stop(logger)
        data = raw.read_bytes()
        sockets = parse(data.decode(errors="replace"))
        problem = capture_problem(data, stopped, ended)
        finished = True
    finally:
        done.set()
        if not finished:                              # cancelled, even after the command ended
            _stop_group(run)
        _stop(control)
        _stop(logger)
        if fd is not None:
            os.close(fd)
        if not args.keep_raw:
            raw.unlink(missing_ok=True)
        _restore(signals)
    control_pid = control.pid if control else None
    mine = kept(sockets, watch, control_pid)
    with open(folder / "connections.csv", "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["pid", "process", "on_behalf_of", "kind", "proto", "local", "remote",
                         "interface", "state", "bytes_in", "bytes_out", "outside"])
        for s in mine:
            writer.writerow([s.pid, s.process, s.epid or "", s.kind, s.proto, s.local, s.remote,
                             s.interface, s.state, s.bytes_in, s.bytes_out, int(outside(s))])
    with open(folder / "held.csv", "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["pid", "process", "connection"])
        writer.writerows(sorted(watch.held))
    summary = summarize(mine, watch, control_pid, problem)
    text = format_summary(summary, command)
    (folder / "summary.txt").write_text(text + "\n")
    print(text, file=out)
    print(f"\nlog: {folder}  (connections.csv, held.csv, summary.txt)", file=out)
    if code != 0:
        print(f"netlog: the command itself failed (exit {code})", file=sys.stderr)
        return code
    return 1 if failed(summary) else 0


if __name__ == "__main__":
    sys.exit(main())
