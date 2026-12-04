"""Run every step on a made-up message history: no personal data needed.

    uv run python scripts/demo.py                 # build the demo, then run every step
    uv run python scripts/demo.py --build-only    # just write the demo snapshot
    uv run python scripts/demo.py --dir PATH      # somewhere other than the default
    uv run python scripts/demo.py --require-model # fail, never skip, without the model

The history (conscience/demo/history.py) is three years of texts with people who
do not exist. It is written as a snapshot in its own data folder — never your
real one — and each step runs as `python -m conscience STEP` with
CONSCIENCE_DATA_DIR pointing there, exactly as on your own data. Everything it
prints is about the made-up people, so it is safe to show anyone.

`narrate` and `ground` need the local model (docs/setup.md, step 9); without it they
are skipped and said to be, and every step before them still runs. With
--require-model (the recorded offline run, scripts/offline_demo.sh) the pinned
model must be ready before anything runs: a server that answers is not enough,
and a run that would skip them fails instead. `ground` is told so too, so a
model gone by the time it starts fails it rather than leaving it to check by
similarity alone. --build-only runs no step, so it needs no model.
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from conscience.db import DEFAULT_DATA_DIR, ensure_local  # noqa: E402
from conscience.demo import history  # noqa: E402

DEFAULT_DIR = DEFAULT_DATA_DIR.parent / "conscience-demo"
STEPS = ["ingest", "resolve", "graph", "shape", "retrieve", "narrate", "ground", "visual", "verify"]
NEEDS_MODEL = {"narrate", "ground"}


class NotADemoFolder(RuntimeError):
    pass


def check_folder(path: Path) -> None:
    """Only ever write into an empty folder or one this script made: never over
    real data, and never into the real data folder, whatever it holds."""
    path = Path(path).expanduser()
    real = Path(os.environ.get("CONSCIENCE_DATA_DIR", DEFAULT_DATA_DIR)).expanduser()
    for other in {DEFAULT_DATA_DIR, real}:
        if path.resolve() == other.resolve():
            raise NotADemoFolder(f"{path} is your real data folder; the demo needs its own")
    if path.exists() and any(path.iterdir()) and not (path / history.MARKER).exists():
        raise NotADemoFolder(f"{path} holds files the demo did not make; pick an empty folder")


def model_ready() -> bool:
    from conscience.narrate import llm
    try:
        llm.Ollama()
        return True
    except llm.ModelUnavailable:
        return False


def main(argv=None, out=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR,
                        help=f"the demo's data folder (default: {DEFAULT_DIR})")
    parser.add_argument("--build-only", action="store_true", help="write the snapshot, run nothing")
    parser.add_argument("--steps", nargs="+", choices=STEPS, default=STEPS)
    parser.add_argument("--require-model", action="store_true",
                        help="fail instead of skipping narrate and ground without the model")
    args = parser.parse_args(argv)
    out = out or sys.stdout
    folder = args.dir.expanduser()
    try:
        check_folder(folder)
    except NotADemoFolder as error:
        print(f"demo: {error}", file=sys.stderr)
        return 2
    ready = None
    if args.require_model and not args.build_only and NEEDS_MODEL & set(args.steps):
        ready = model_ready()
        if not ready:
            print("demo: narrate and ground need the pinned local model, and it is not ready"
                  " (`uv run python -m conscience doctor` says why): nothing was run",
                  file=sys.stderr)
            return 1
    folder.mkdir(parents=True, exist_ok=True)
    ensure_local(folder)
    (folder / "memory.db").unlink(missing_ok=True)      # each run starts from the snapshot
    counts = history.build(folder)
    print(f"demo: {counts['messages']:,} made-up messages ({counts['in_seconds']:,} dated in"
          f" seconds, {counts['in_blob']:,} with their text only in attributedBody,"
          f" {counts['tapbacks']:,} tapbacks) -> {folder}", file=out, flush=True)
    if args.build_only:
        print(f"\nRun any step on it with:  CONSCIENCE_DATA_DIR='{folder}' uv run python -m conscience"
              " STEP", file=out)
        return 0
    env = {**os.environ, "CONSCIENCE_DATA_DIR": str(folder)}
    for step in args.steps:
        if step in NEEDS_MODEL:
            ready = model_ready() if ready is None else ready
            if not ready:
                print(f"\n=== {step}: skipped — the local model is not running (docs/setup.md, step 9)",
                      file=out, flush=True)
                continue
        print(f"\n=== {step}", file=out, flush=True)
        live = out is sys.stdout          # a terminal sees each step as it runs
        command = [sys.executable, "-m", "conscience", step]
        if args.require_model and step == "ground":
            command.append("--require-model")     # narrate always needs it; ground falls back
        done = subprocess.run(command, env=env,
                              stdout=None if live else subprocess.PIPE,
                              stderr=None if live else subprocess.STDOUT, text=True)
        if done.stdout:
            print(done.stdout, end="", file=out)
        if done.returncode != 0:
            print(f"demo: `{step}` failed (exit {done.returncode})", file=sys.stderr)
            return done.returncode
    if "visual" in args.steps:
        print(f"\nOpen the page:  open '{folder / 'visual' / 'index.html'}'", file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
