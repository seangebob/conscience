# The world's cities, regions and countries, from a file fetched once and pinned by hash. Reads
# only: scripts/fetch_places.py is the one that downloads.

import gzip
import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

NAME = "places-2026-12-26.tsv.gz"
SIZE = 3_869_273
SHA256 = "545971b1e5e8b59fdfbbf579c2ab9b87c466518561c9389057f60a7fa738696d"
URL = f"https://github.com/seangebob/conscience/releases/download/places/{NAME}"

# Beside the embedding model, not in the data folder: it is not personal, and the demo, which has a
# data folder of its own, reads the same copy.
DEFAULT_DIR = Path.home() / "Library" / "Caches" / "conscience" / "places"
PLACES_DIR = Path(os.environ.get("CONSCIENCE_PLACES_DIR", DEFAULT_DIR))
FETCH = "uv run python scripts/fetch_places.py"

KINDS = ("city", "region", "country")
COLUMNS = ("geonameid", "kind", "name", "lat", "lon", "country", "admin1", "population", "alternates")


class PlacesMissing(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Entry:
    # One place, its names as GeoNames writes them.
    geonameid: int
    kind: str                       # one of KINDS
    name: str
    lat: float
    lon: float
    country: str                    # ISO 3166, two letters
    admin1: str                     # GeoNames' code for the region, unique only within a country
    population: int                 # 0 when GeoNames has none
    alternates: tuple[str, ...] = ()     # other names in use today, in any language


def path() -> Path:
    return PLACES_DIR / NAME


def problems(file: Path | None = None) -> list[str]:
    # What is wrong with the file, if anything. Empty means usable.
    file = file or path()
    if not file.exists():
        return [f"{file.name} is missing"]
    size = file.stat().st_size
    if size != SIZE:
        return [f"{file.name} is {size:,} bytes, not {SIZE:,}"]
    if hashlib.sha256(file.read_bytes()).hexdigest() != SHA256:
        return [f"{file.name} does not match its pinned hash"]
    return []


def load(file: Path | None = None) -> list[Entry]:
    # Every place, by geonameid. With no `file`, the pinned one, checked first.
    if file is None:
        file = path()
        found = problems(file)
        if found:
            raise PlacesMissing(f"place list not usable ({'; '.join(found)}) in {file.parent}.\n"
                                f"          Fetch it once with `{FETCH}`.")
    with gzip.open(file, "rt", encoding="utf-8", newline="\n") as lines:
        header = tuple(next(lines, "").rstrip("\n").split("\t"))
        if header != COLUMNS:
            raise ValueError(f"{file.name}: its columns are not the ones expected")
        return [_entry(line.rstrip("\n").split("\t")) for line in lines]


def _entry(row: list[str]) -> Entry:
    number, kind, name, lat, lon, country, admin1, population, alternates = row
    return Entry(int(number), kind, name, float(lat), float(lon), country, admin1, int(population),
                 tuple(alternates.split("|")) if alternates else ())
