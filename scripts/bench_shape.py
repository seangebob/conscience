"""Runtime of `conscience shape`, old beside new, on made-up histories.

    uv run python scripts/bench_shape.py            # the recorded run: about 5 minutes
    uv run python scripts/bench_shape.py --small    # seconds; the tests run this

Made-up histories only (conscience/demo/variety.py), so everything it prints
can be shown. Each profile is written, ingested and resolved, then its shapes
are built twice: with the old detector and lookups, kept in
tests/test_shape_scaling.py, and with the code as it is. A row is reported
only if the two wrote the same shapes, changepoints and evidence.
"""

import argparse
import contextlib
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from conscience.db import open_memory  # noqa: E402
from conscience.demo import variety  # noqa: E402
from conscience.signal import changepoints, frequency, shapes, verify  # noqa: E402
from tests.test_shape_scaling import old_brackets, old_detect  # noqa: E402

PROFILES = ["typical", "large", "old-mac"]
COLUMNS = ["profile", "messages", "weeks", "relationships", "changepoints", "detect old", "detect new",
           "evidence old", "evidence new", "build old", "build new", "faster", "weekly counts", "verify"]


def timed(work, spent, name):
    def run(*args, **kwargs):
        start = time.perf_counter()
        try:
            return work(*args, **kwargs)
        finally:
            spent[name] = spent.get(name, 0.0) + time.perf_counter() - start
    return run


def build(conn, detect, brackets) -> tuple[dict, list]:
    """The seconds each part took, and every row it wrote."""
    spent: dict[str, float] = {}
    with mock.patch.object(changepoints, "detect", timed(detect, spent, "detect")), \
            mock.patch.object(shapes, "_brackets", timed(brackets, spent, "evidence")):
        timed(shapes.build_shapes, spent, "build")(conn)
    return spent, [conn.execute(f"SELECT * FROM {table} ORDER BY 1, 2, 3").fetchall()
                   for table in ("shapes", "changepoints")]


def case(name: str, small: bool, parent: Path) -> dict:
    profile = variety.PROFILES[name]
    folder = parent / name
    variety.build(folder, variety.scaled(profile, 0.1) if small else profile)
    for step in ("ingest", "resolve"):
        subprocess.run([sys.executable, "-m", "conscience", step], cwd=ROOT, check=True,
                       stdout=subprocess.DEVNULL,
                       env={**os.environ, "CONSCIENCE_DATA_DIR": str(folder)})
    with contextlib.closing(open_memory(folder / "memory.db")) as conn:
        spent: dict[str, float] = {}
        series = timed(frequency.build_series, spent, "weekly counts")(conn)
        # Bound now: build() replaces both names while it runs.
        new, wrote = build(conn, changepoints.detect, shapes._brackets)
        findings = timed(verify.run_checks, spent, "verify")(conn)
        assert all(f.ok or f.advisory for f in findings)
        old, before = build(conn, old_detect, old_brackets)
        assert [list(map(tuple, t)) for t in wrote] == [list(map(tuple, t)) for t in before], \
            f"{name}: old and new differ"
        return {"profile": name, "weeks": series["corpus_weeks"], "relationships": series["eligible"],
                "messages": conn.execute("SELECT count(*) FROM messages").fetchone()[0],
                "changepoints": len(wrote[1]), "faster": f"{old['build'] / new['build']:.0f}×", **spent,
                **{f"{k} old": v for k, v in old.items()}, **{f"{k} new": v for k, v in new.items()}}


def main(argv=None, out=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--small", action="store_true", help="each profile at a tenth of its size")
    parser.add_argument("--profiles", nargs="+", choices=list(variety.PROFILES), default=PROFILES)
    args = parser.parse_args(argv)
    out = out or sys.stdout
    print(f"Python {platform.python_version()}, {platform.machine()}. Times in seconds; every row"
          " checked old == new first.\n", file=out)
    print("| " + " | ".join(COLUMNS) + " |\n|" + "---|" * len(COLUMNS), file=out)
    with tempfile.TemporaryDirectory(prefix="conscience-bench-shape-") as parent:
        for name in args.profiles:
            row = case(name, args.small, Path(parent))
            print("| " + " | ".join(f"{v:.2f}" if isinstance(v := row.get(c, 0.0), float) else
                                     f"{v:,}" if isinstance(v, int) else v for c in COLUMNS) + " |",
                  file=out, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
