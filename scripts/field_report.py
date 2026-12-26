# Runs the pipeline on your messages and prints a report that is safe to share: no names, text or
# paths. Read it before sending it.

import argparse
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from conscience.db import CHAT_DB, DATA_DIR  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FRAME = re.compile(r'^\s*File "(?P<path>[^"]+)", line (?P<line>\d+), in (?P<func>[\w<>.]+)\s*$')
ERROR = re.compile(r"^(?P<kind>[A-Za-z_][\w.]*)(:|$)")
from variety import counts, run_step  # noqa: E402

STEPS = ["ingest", "resolve", "graph", "shape", "retrieve", "visual", "verify"]
MODEL_STEPS = ["narrate", "ground"]


def _sysctl(name: str) -> str:
    try:
        return subprocess.run(["sysctl", "-n", name], capture_output=True, text=True).stdout.strip()
    except OSError:
        return "?"


def machine() -> str:
    memory = _sysctl("hw.memsize")
    gb = f"{int(memory) / 2**30:.0f} GB" if memory.isdigit() else "?"
    return (f"{_sysctl('machdep.cpu.brand_string') or platform.machine()}, {gb} memory,"
            f" macOS {platform.mac_ver()[0] or '?'}, Python {platform.python_version()}")


def _code_path(path: str) -> str:
    # A traceback's file, relative to the repo or site-packages, else its name alone. Never a folder
    # of yours.
    resolved = Path(path)
    try:
        return str(resolved.resolve().relative_to(ROOT))
    except (ValueError, OSError):
        pass
    if "site-packages/" in path:
        return path.split("site-packages/", 1)[1]
    return resolved.name


def failure_summary(log: str) -> list[str]:
    # The last traceback's error kind and frames only: its message could quote a handle or a name.
    lines = log.splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith("Traceback (most recent call last):")]
    if not starts:
        return ["no Python traceback; the step's own message is only in the full log"]
    frames, kind = [], None
    for line in lines[starts[-1] + 1:]:
        if m := FRAME.match(line):
            frames.append(f"{_code_path(m['path'])}:{m['line']} in {m['func']}")
        elif not line.startswith(" ") and (m := ERROR.match(line)):
            kind = m["kind"]
            break
    return [f"error: {kind or 'unknown'} (message left out)"] + [f"  at {f}" for f in frames[-8:]]


def keep_for_owner(log: Path, step: str) -> Path:
    """The full log, readable only by you, beside your data."""
    kept = DATA_DIR / f"field-report-{step}.log"
    kept.unlink(missing_ok=True)
    fd = os.open(kept, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(log.read_text(errors="replace"))
    return kept


def main(argv=None, out=None) -> int:
    parser = argparse.ArgumentParser(description="Run the pipeline on your own messages and print a report that's safe to share.")
    parser.add_argument("--with-model", action="store_true", help="also run narrate and ground")
    args = parser.parse_args(argv)
    out = out or sys.stdout
    if not CHAT_DB.exists():
        print("field_report: no snapshot yet; run ./scripts/snapshot.sh first", file=sys.stderr)
        return 2
    steps = STEPS[:-2] + (MODEL_STEPS if args.with_model else []) + STEPS[-2:]
    logs = Path(tempfile.mkdtemp(prefix="conscience-report-"))
    try:
        print(f"conscience field report\n\n{machine()}\n", file=out)
        print("| step | exit | seconds | peak MB |\n|---|---|---|---|", file=out, flush=True)
        failed = None
        for step in steps:
            r = run_step(step, DATA_DIR, logs)
            print(f"| {step} | {r['exit']} | {r['seconds']:.1f} | {r['MB']:.0f} |", file=out, flush=True)
            if r["exit"] != 0:
                failed = r
                break
        found = counts(DATA_DIR)
        if found:
            print("\n" + ", ".join(f"{k} {v:,}" if isinstance(v, int) else f"{k} -"
                                   for k, v in found.items()), file=out)
        if failed:
            home = str(Path.home())
            summary = failure_summary(failed["log"].read_text(errors="replace"))
            kept = keep_for_owner(failed["log"], failed["step"])
            print(f"\n`{failed['step']}` failed:\n", file=out)
            print("    " + "\n    ".join(line.replace(home, "~") for line in summary), file=out)
            print(f"\nThe full log may show names or handles, so it is not in this report:"
                  f" it is kept for you only, as {kept.name} in your data folder.", file=out)
            print(f"field_report: the full log is at {kept}", file=sys.stderr)
        return 1 if failed else 0
    finally:
        shutil.rmtree(logs, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
