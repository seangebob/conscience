"""Run the pipeline on made-up histories of many shapes, not just the demo's.

    uv run python scripts/variety.py                     # every profile: several minutes
    uv run python scripts/variety.py --small             # each at a tenth of its size: about a minute
    uv run python scripts/variety.py --profiles old-mac unlinked
    uv run python scripts/variety.py --dir PATH          # default: a fresh temporary folder

Each profile (conscience/demo/variety.py) is written as a snapshot in a folder
of its own, then every step that needs no language model runs on it, as
`python -m conscience STEP` with CONSCIENCE_DATA_DIR pointing there, exactly
as on real data. For each step it records the exit code, the time and the
step's peak memory; then the counts that came out. Everyone in these
histories is made up, so all of it can be shown. A step's own output goes to
a log in its profile's folder, and the last lines of a failed step are printed.

Exit status: 0 if every step of every profile passed, 1 otherwise.
"""

import argparse
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]      # `-m conscience` is found from here
sys.path.insert(0, str(ROOT))
from conscience.demo import history, variety  # noqa: E402

STEPS = ["ingest", "resolve", "graph", "shape", "retrieve", "visual", "verify"]
COUNTS = {
    "messages": "SELECT count(*) FROM messages",
    "people": "SELECT count(*) FROM persons",
    "edges": "SELECT count(*) FROM edges",
    "shapes": "SELECT count(*) FROM shapes",
    "windows": "SELECT count(*) FROM windows",
}


def run_step(step: str, folder: Path, logs: Path | None = None) -> dict:
    """One step in its own process: exit code, seconds, and its peak memory.
    Its output goes to a log in `logs` (default: the folder's logs/)."""
    env = {**os.environ, "CONSCIENCE_DATA_DIR": str(folder), "CONSCIENCE_NO_OPEN": "1"}
    log = (logs or folder / "logs") / f"{step}.txt"
    log.parent.mkdir(exist_ok=True)
    start = time.perf_counter()
    with open(log, "w") as out:
        # Everyone here is made up, so the page is written with every message.
        extra = ["--messages"] if step == "visual" else []
        proc = subprocess.Popen([sys.executable, "-m", "conscience", step, *extra], env=env, cwd=ROOT,
                                stdout=out, stderr=subprocess.STDOUT)
        _, status, usage = os.wait4(proc.pid, 0)
    proc.returncode = os.waitstatus_to_exitcode(status)
    peak = usage.ru_maxrss / (1e6 if sys.platform == "darwin" else 1e3)   # bytes on macOS, KB on Linux
    return {"step": step, "exit": proc.returncode, "seconds": time.perf_counter() - start,
            "MB": peak, "log": log}


def counts(folder: Path) -> dict:
    db = folder / "memory.db"
    if not db.exists():
        return {}
    out = {}
    with closing(sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        for name, sql in COUNTS.items():
            try:
                out[name] = conn.execute(sql).fetchone()[0]
            except sqlite3.Error:
                out[name] = None
    return out


def run_profile(profile: variety.Profile, parent: Path, steps: list[str], out) -> bool:
    folder = parent / profile.name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "memory.db").unlink(missing_ok=True)
    start = time.perf_counter()
    made = variety.build(folder, profile)
    print(f"\n## {profile.name}: {made['rows']:,} chat.db rows, {made['people']} people,"
          f" {made['groups']} groups ({made['in_seconds']:,} dated in seconds, {made['in_blob']:,} text"
          f" only in the blob, {made['unlinked']:,} without a chat) — written in"
          f" {time.perf_counter() - start:.1f} s\n", file=out, flush=True)
    print("| step | exit | seconds | peak MB |\n|---|---|---|---|", file=out)
    ok = True
    for step in steps:
        r = run_step(step, folder)
        print(f"| {step} | {r['exit']} | {r['seconds']:.1f} | {r['MB']:.0f} |", file=out, flush=True)
        if r["exit"] != 0:
            ok = False
            tail = r["log"].read_text(errors="replace").splitlines()[-12:]
            print("\n  " + "\n  ".join(tail) + "\n", file=out)
            break                                  # later steps need this one
    found = counts(folder)
    if found:
        print("\n" + ", ".join(f"{k} {v:,}" if isinstance(v, int) else f"{k} -" for k, v in found.items()),
              file=out)
    return ok


def main(argv=None, out=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--profiles", nargs="+", choices=list(variety.PROFILES), default=list(variety.PROFILES))
    parser.add_argument("--small", action="store_true", help="each profile at a tenth of its size")
    parser.add_argument("--steps", nargs="+", choices=STEPS, default=STEPS)
    parser.add_argument("--dir", type=Path, help="parent folder for the profiles (default: a new temporary one)")
    args = parser.parse_args(argv)
    out = out or sys.stdout
    parent = args.dir.expanduser() if args.dir else Path(tempfile.mkdtemp(prefix="conscience-variety-"))
    # Each profile's folder is rebuilt (memory.db deleted, snapshot replaced),
    # so every one is checked before anything is written.
    try:
        if history.is_real_data_folder(parent):
            raise history.NotADemoFolder(f"{parent} is your real data folder; variety.py needs its own")
        for name in args.profiles:
            history.check_folder(parent / name, "variety.py")
    except history.NotADemoFolder as error:
        print(f"variety: {error}", file=sys.stderr)
        return 2
    print(f"Profiles in {parent}", file=out)
    failed = []
    for name in args.profiles:
        profile = variety.PROFILES[name]
        if args.small:
            profile = variety.scaled(profile, 0.1)
        if not run_profile(profile, parent, args.steps, out):
            failed.append(name)
    print(f"\n{len(args.profiles) - len(failed)} of {len(args.profiles)} profiles passed every step"
          + (f"; failed: {', '.join(failed)}" if failed else ""), file=out)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
