# M3.3: where each kept place is, from the public list on this Mac. A name that could be two places is
# marked, never guessed.

import math
import sqlite3
import unicodedata
from collections import Counter, defaultdict

from conscience.graph import gazetteer

SAME_PLACE_KM = 50   # matches this close are one place: Singapore the country and the city
MUCH_LARGER = 10     # a place this many times larger, also called this, puts the name in doubt
SMALL_TOWN = 15_000  # below this, any larger place also called this does

# Names the list doesn't settle by itself -> geonameid. "new york" alone would match only the state.
KNOWN = {
    "ny": 5128581, "new york": 5128581, "la": 5368361, "sf": 5391959, "dc": 4140963,
    "uk": 2635167, "us": 6252001, "usa": 6252001,
}
TOO_LARGE = {"eu"}

PLACED = "placed"
AMBIGUOUS = "ambiguous"
# Why a place has no position.
NOT_MAPPABLE = ("a_building", "too_large", "not_in_list")
NO_LIST = "no_list"          # the list isn't on this Mac: fetch it, and look them up again
LOCATE = "uv run python -m conscience places --locate"

SCHEMA = f"""CREATE TABLE place_coords (
    place      TEXT PRIMARY KEY,   -- place_candidates.name
    status     TEXT NOT NULL CHECK (status IN
               ({", ".join(repr(s) for s in (PLACED, AMBIGUOUS, *NOT_MAPPABLE, NO_LIST))})),
    matches    INTEGER NOT NULL,   -- entries in the list with this name
    geonameid  INTEGER,
    kind       TEXT CHECK (kind IN ('city', 'region', 'country')),
    lat        REAL CHECK (lat BETWEEN -90 AND 90),
    lon        REAL CHECK (lon BETWEEN -180 AND 180),
    country    TEXT,
    admin1     TEXT,
    chosen_by  TEXT CHECK (chosen_by IN ('lookup', 'owner')),
    CHECK ((status = '{PLACED}') = (geonameid IS NOT NULL AND kind IS NOT NULL
           AND lat IS NOT NULL AND lon IS NOT NULL AND chosen_by IS NOT NULL)),
    CHECK (status = '{PLACED}' OR (geonameid IS NULL AND lat IS NULL AND lon IS NULL))
)"""


def key(name: str) -> str:
    # One spelling for matching: no case, accents or punctuation.
    letters = [c for c in unicodedata.normalize("NFKD", name.casefold())
               if not unicodedata.combining(c)]
    text = "".join("" if c in ".'\u2019" else c if c.isalnum() or unicodedata.category(c)[0] == "M"
                   else " " for c in letters)
    return " ".join(text.split())


def km(a, b) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a.lat, a.lon, b.lat, b.lon))
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2)
    return 2 * 6371 * math.asin(min(1.0, math.sqrt(h)))


class Index:
    # The list, by own name and by other names.

    def __init__(self, entries) -> None:
        self.by_id = {}
        self.own, self.other = defaultdict(dict), defaultdict(dict)
        for e in entries:
            self.by_id[e.geonameid] = e
            self.own[key(e.name)][e.geonameid] = e
            for name in e.alternates:
                self.other[key(name)][e.geonameid] = e

    def matches(self, name: str) -> list:
        # Other names count when nothing is called this, or when a far larger place is: "holland" is
        # a town in Michigan and the Netherlands, but "waterloo" is hardly ever Austin. A small town
        # is in the list to put a name in doubt, never to win it: "bruges" is also one in France.
        k = key(name)
        if not k:
            return []
        own, other = self.own.get(k, {}), self.other.get(k, {})
        if not own:
            return list(other.values())
        largest = max(e.population for e in own.values())
        factor = 1 if largest < SMALL_TOWN else MUCH_LARGER
        return list({**own, **{i: e for i, e in other.items()
                               if e.population >= factor * max(largest, 1)}}.values())


def locate(name: str, label: str, index: Index) -> tuple[str, int, object | None]:
    # (status, matches, the entry when placed) for one kept place.
    k = key(name)
    if k in TOO_LARGE:
        return "too_large", 0, None
    if k in KNOWN:
        return PLACED, 1, index.by_id[KNOWN[k]]
    if label == "FAC":
        return "a_building", 0, None
    found = index.matches(name)
    if not found:
        return "not_in_list", 0, None
    if all(km(a, b) <= SAME_PLACE_KM for i, a in enumerate(found) for b in found[:i]):
        # The city first: it is the point people mean.
        rank = {"city": 0, "region": 1, "country": 2}
        return PLACED, len(found), min(found, key=lambda e: (rank[e.kind], -e.population,
                                                             e.geonameid))
    return AMBIGUOUS, len(found), None


def locate_places(conn: sqlite3.Connection, entries=None) -> Counter:
    # Fill place_coords, one row for every kept place. Runs in the caller's transaction.
    conn.execute(SCHEMA)
    if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'place_candidates'").fetchone():
        return Counter()
    kept = conn.execute(
        "SELECT name, label FROM place_candidates WHERE kept = 1 ORDER BY name").fetchall()
    if not kept:
        return Counter()
    index = None
    try:
        index = Index(gazetteer.load() if entries is None else entries)
    except gazetteer.PlacesMissing:
        pass
    counts: Counter = Counter()
    for name, label in kept:
        status, matches, e = locate(name, label, index) if index else (NO_LIST, 0, None)
        counts[status] += 1
        conn.execute(
            "INSERT INTO place_coords (place, status, matches, geonameid, kind, lat, lon, country,"
            " admin1, chosen_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (name, status, matches, *((e.geonameid, e.kind, e.lat, e.lon, e.country, e.admin1,
                                       "lookup") if e else (None,) * 7)))
    return counts


def waiting(conn: sqlite3.Connection) -> bool:
    # Whether kept places have no position only because the lookup hasn't run with the list.
    tables = {name for (name,) in conn.execute("SELECT name FROM sqlite_master")}
    if "place_candidates" not in tables:
        return False
    left = "" if "place_coords" not in tables else (
        f" AND name IN (SELECT place FROM place_coords WHERE status = '{NO_LIST}')")
    return bool(conn.execute(
        f"SELECT 1 FROM place_candidates WHERE kept = 1{left} LIMIT 1").fetchone())


def look_up_again(conn: sqlite3.Connection) -> Counter:
    # The lookup alone: nothing else in the graph changes, so nothing built on it is out of date.
    entries = gazetteer.load()      # before anything is dropped
    conn.execute("SELECT 1 FROM place_candidates LIMIT 1")
    conn.isolation_level = None
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DROP TABLE IF EXISTS place_coords")
        counts = locate_places(conn, entries)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return counts


def format_counts(counts: Counter) -> list[str]:
    if counts[NO_LIST]:
        return [f"places on the map               0   (the place list isn't here: `{gazetteer.FETCH}`,"
                " then `{LOCATE}`)"]
    lines = [f"places on the map          {counts[PLACED]:>6,}"]
    for status, why in ((AMBIGUOUS, "the name belongs to more than one place"),
                        ("not_in_list", "not in the place list"),
                        ("a_building", "a building, which the list doesn't hold"),
                        ("too_large", "too large for one point")):
        if counts[status]:
            lines.append(f"  not on it                {counts[status]:>6,}   ({why})")
    return lines
