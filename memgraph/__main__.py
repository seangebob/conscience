"""Entry point. Everything the pipeline does runs under the network guard.

Usage: uv run python -m memgraph doctor [--open-settings]
"""

import argparse
import subprocess
import sys

from memgraph import doctor, netguard


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="memgraph")
    sub = parser.add_subparsers(dest="command", required=True)
    d = sub.add_parser("doctor", help="check prerequisites and snapshot state")
    d.add_argument("--open-settings", action="store_true",
                   help="open the Full Disk Access settings pane")
    args = parser.parse_args(argv)

    netguard.install()  # every code path in this process is offline from here on

    if args.command == "doctor":
        if args.open_settings:
            subprocess.run(["open", doctor.FDA_PANE], check=False)
        return 0 if doctor.report(doctor.run_checks()) else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
