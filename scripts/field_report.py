"""Run the pipeline on your own messages and print a report that's safe to share.

    uv run python scripts/field_report.py                # every step that needs no model
    uv run python scripts/field_report.py --with-model   # narrate and ground too

conscience has only been run on one person's real history. This runs the
same steps you would, on your snapshot (take one first: ./scripts/snapshot.sh),
and prints what someone fixing it needs, and nothing else:

  your Mac       chip, memory, macOS and Python versions
  each step      whether it passed, how long it took, its peak memory
  the counts     messages, people, edges, shapes and windows, totals only

No name, handle, place or message text is printed, and your home folder is
written as ~ (a path would show your username). The steps' own output goes to a temporary folder
and is deleted afterwards, except for a failed step: its last lines are
printed, and they are the step's usual counts-only output or a Python error.
Read the report before sending it anywhere.
"""

import argparse
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from conscience.db import CHAT_DB, DATA_DIR  # noqa: E402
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


def main(argv=None, out=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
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
            tail = [line.replace(home, "~") for line in
                    failed["log"].read_text(errors="replace").splitlines()[-15:]]
            print(f"\n`{failed['step']}` failed. Its last lines (check them before sending):\n", file=out)
            print("    " + "\n    ".join(tail), file=out)
        return 1 if failed else 0
    finally:
        shutil.rmtree(logs, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
