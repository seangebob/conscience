"""Entry point. Everything the pipeline does runs under the network guard.

Usage:
  uv run python -m memgraph doctor [--open-settings]
  uv run python -m memgraph ingest                 # M1: snapshot -> memory.db (prints counts only)
  uv run python -m memgraph resolve                # M2: handles -> people (counts only)
  uv run python -m memgraph spot-check [-n 10]     # prints message text: run it yourself
"""

import argparse
import json
import sqlite3
import subprocess
import sys
from datetime import datetime

from memgraph import doctor, netguard
from memgraph.db import SyncedLocationError


def cmd_ingest() -> int:
    from memgraph.db import CHAT_DB, MEMORY_DB, SNAPSHOT_DIR, open_memory, open_snapshot
    from memgraph.ingest.pipeline import format_report, ingest
    from memgraph.sources.imessage import IMessageSource

    manifest = SNAPSHOT_DIR / "manifest.json"
    sha = json.loads(manifest.read_text())["chat_db"]["sha256"] if manifest.exists() else None
    source = IMessageSource(open_snapshot(CHAT_DB))
    report = ingest(source, open_memory(MEMORY_DB), snapshot_sha256=sha)
    print(format_report(report))
    print(f"\nwrote {MEMORY_DB}")
    coverage = report.get("text_coverage")
    return 0 if coverage is None or coverage >= 0.98 else 1


def cmd_resolve(region: str | None) -> int:
    from memgraph.db import MEMORY_DB, open_memory
    from memgraph.resolve.handles import format_report, resolve_handles

    report = resolve_handles(open_memory(MEMORY_DB), default_region=region)
    print(format_report(report))
    return 0 if report["classified"] == report["handles"] else 1


def cmd_spot_check(n: int, seed: int | None) -> int:
    from memgraph.db import MEMORY_DB, open_memory
    from memgraph.ingest.pipeline import spot_check

    print("Compare each line against the Messages app: same day, time, and text.\n")
    for r in spot_check(open_memory(MEMORY_DB), n, seed):
        local = datetime.fromtimestamp(r["ts_unix"]).astimezone().strftime("%Y-%m-%d %H:%M %Z")
        who = "me" if r["is_from_me"] else r["sender"]
        where = r["chat_name"] or (f"direct with {r['counterpart']}" if r["chat_kind"] == "direct" else "group")
        text = r["text"].replace("\n", " ")
        print(f"#{r['id']:<6} {local}  [{where}]  {who}: {text[:70]}{'…' if len(text) > 70 else ''}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="memgraph")
    sub = parser.add_subparsers(dest="command", required=True)
    d = sub.add_parser("doctor", help="check prerequisites and snapshot state")
    d.add_argument("--open-settings", action="store_true",
                   help="open the Full Disk Access settings pane")
    sub.add_parser("ingest", help="M1: build memory.db messages from the snapshot")
    r = sub.add_parser("resolve", help="M2: normalize and classify handles")
    r.add_argument("--region", default=None,
                   help="ISO country for phone numbers written in local form "
                        "(default: the region most handles carry)")
    s = sub.add_parser("spot-check", help="print sample messages to verify against the Messages app")
    s.add_argument("-n", type=int, default=10)
    s.add_argument("--seed", type=int, default=None)
    args = parser.parse_args(argv)

    netguard.install()  # every code path in this process is offline from here on

    if args.command == "doctor":
        if args.open_settings:
            subprocess.run(["open", doctor.FDA_PANE], check=False)
        return 0 if doctor.report(doctor.run_checks()) else 1
    try:
        if args.command == "ingest":
            return cmd_ingest()
        if args.command == "resolve":
            return cmd_resolve(args.region)
        if args.command == "spot-check":
            return cmd_spot_check(args.n, args.seed)
    except (OSError, json.JSONDecodeError, sqlite3.Error, SyncedLocationError) as error:
        if (args.command in ("spot-check", "resolve") and isinstance(error, sqlite3.OperationalError)
                and "no such table" in str(error)):
            detail = "No ingested messages found. Run `uv run python -m memgraph ingest` first."
        else:
            detail = str(error)
        print(f"memgraph: {detail}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
