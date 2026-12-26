# Makes places.tsv.gz: real rows from the pinned place list, enough to test matching without it.
# Run after a new list is pinned: uv run python tests/fixtures/make_places.py [LIST]

import gzip
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from conscience.graph import gazetteer, locate  # noqa: E402

# Every place with one of these names, so a name is as ambiguous here as in the full list. The names
# in meant.tsv and meant_beside.tsv are added, with every place each could mean.
NAMES = {
    "Toronto", "Montréal", "London", "Paris", "Vancouver", "Ottawa", "Kingston", "Waterloo",
    "Ontario", "Georgia", "Quebec", "Québec", "Singapore", "New York", "New York City",
    "Los Angeles", "Los Ángeles", "San Francisco", "Washington", "United Kingdom", "United States",
    "Canada", "Japan", "England", "Tokyo", "Holland", "The Netherlands", "Austin", "New Britain",
    "Elmira", "Truro", "Bathurst", "Pembroke", "Bruges", "Brugge", "Stanford", "Stanford-le-Hope",
}


def meant_names() -> set[str]:
    names = {"leeds", "houston", "brisbane", "delhi"}     # the homes, with toronto
    for file, column in (("meant.tsv", 1), ("meant_beside.tsv", 0), ("meant_beside.tsv", 2)):
        lines = Path(__file__).with_name(file).read_text().splitlines()
        rows = [line.split("\t") for line in lines if not line.startswith("#")][1:]
        names.update(name for row in rows for name in row[column].split(","))
    return names


def main() -> int:
    source = Path(sys.argv[1]) if len(sys.argv) > 1 else gazetteer.path()
    header, *rows = gzip.decompress(source.read_bytes()).decode().splitlines()
    index = locate.Index(gazetteer.load(source))
    wanted = {e.geonameid for name in meant_names() for e in index.matches(name)}
    name = gazetteer.COLUMNS.index("name")
    kept = [row for row in rows if (cells := row.split("\t"))[name] in NAMES
            or int(cells[0]) in wanted]
    out = Path(__file__).with_name("places.tsv.gz")
    out.write_bytes(gzip.compress(("\n".join([header, *kept]) + "\n").encode(), 9, mtime=0))
    print(f"{len(kept)} places, {out.stat().st_size:,} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
