# Makes places.tsv.gz: real rows from the pinned place list, enough to test matching without it.
# Run after a new list is pinned: uv run python tests/fixtures/make_places.py [LIST]

import gzip
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from conscience.graph import gazetteer  # noqa: E402

# Every place with one of these names, so a name is as ambiguous here as in the full list.
NAMES = {
    "Toronto", "Montréal", "London", "Paris", "Vancouver", "Ottawa", "Kingston", "Waterloo",
    "Ontario", "Georgia", "Quebec", "Québec", "Singapore", "New York", "New York City",
    "Los Angeles", "Los Ángeles", "San Francisco", "Washington", "United Kingdom", "United States",
    "Canada", "Japan", "England", "Tokyo", "Holland", "The Netherlands", "Austin", "New Britain",
    "Elmira", "Truro", "Bathurst", "Pembroke", "Bruges", "Brugge", "Stanford", "Stanford-le-Hope",
}


def main() -> int:
    source = Path(sys.argv[1]) if len(sys.argv) > 1 else gazetteer.path()
    header, *rows = gzip.decompress(source.read_bytes()).decode().splitlines()
    name = gazetteer.COLUMNS.index("name")
    kept = [row for row in rows if row.split("\t")[name] in NAMES]
    out = Path(__file__).with_name("places.tsv.gz")
    out.write_bytes(gzip.compress(("\n".join([header, *kept]) + "\n").encode(), 9, mtime=0))
    print(f"{len(kept)} places, {out.stat().st_size:,} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
