# M3.3: where each kept place is, from the public list on this Mac. A name that could be two places is
# decided by the owner, or by evidence that clearly favours one, and is otherwise marked.

import hashlib
import json
import math
import sqlite3
import unicodedata
from collections import Counter, defaultdict

from conscience.graph import choices, choose, drop_positions, gazetteer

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
SET_ASIDE = "set_aside"      # the owner says it is none of the places it could be
# Why a place has no position.
NOT_MAPPABLE = ("a_building", "too_large", "not_in_list")
NO_LIST = "no_list"          # the list isn't on this Mac: fetch it, and look them up again
LOCATE = "uv run python -m conscience places --locate"
ASK = "uv run python -m conscience places --ambiguous"

SCHEMA = [f"""CREATE TABLE place_coords (
    place      TEXT PRIMARY KEY,   -- place_candidates.name
    status     TEXT NOT NULL CHECK (status IN
               ({", ".join(repr(s) for s in (PLACED, AMBIGUOUS, SET_ASIDE, *NOT_MAPPABLE, NO_LIST))})),
    matches    INTEGER NOT NULL,   -- entries in the list with this name
    geonameid  INTEGER,
    kind       TEXT CHECK (kind IN ('city', 'region', 'country')),
    lat        REAL CHECK (lat BETWEEN -90 AND 90),
    lon        REAL CHECK (lon BETWEEN -180 AND 180),
    country    TEXT,
    admin1     TEXT,
    chosen_by  TEXT CHECK (chosen_by IN
               ('lookup', 'evidence', 'owner')),   -- one match, choose.py, or places.toml
    CHECK ((status = '{PLACED}') = (geonameid IS NOT NULL AND kind IS NOT NULL
           AND lat IS NOT NULL AND lon IS NOT NULL AND chosen_by IS NOT NULL)),
    CHECK (status = '{PLACED}' OR (geonameid IS NULL AND lat IS NULL AND lon IS NULL))
)""",
    # Every place a name could be, likeliest first, for the owner to choose from.
    """CREATE TABLE place_options (
    place      TEXT NOT NULL,      -- place_coords.place
    rank       INTEGER NOT NULL,   -- 1 is the likeliest
    geonameid  INTEGER NOT NULL,
    described  TEXT NOT NULL,      -- "London, Ontario, Canada"
    kind       TEXT NOT NULL,
    population INTEGER NOT NULL,
    score      REAL,               -- NULL for one only offered, never weighed
    PRIMARY KEY (place, rank)
)""",
    # What the lookup used, to tell when it should run again.
    """CREATE TABLE place_lookup (
    id      INTEGER PRIMARY KEY CHECK (id = 1),
    list    TEXT,                  -- the list's hash; NULL when it wasn't here
    choices TEXT NOT NULL          -- of the owner's choices
)"""]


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
        self.regions, self.countries = {}, {}
        self.own, self.other = defaultdict(dict), defaultdict(dict)
        for e in entries:
            self.by_id[e.geonameid] = e
            if e.kind == "region":
                self.regions[e.country, e.admin1] = e.name
            elif e.kind == "country":
                self.countries[e.country] = e.name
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


    def described(self, e) -> str:
        # "London, Ontario, Canada", as far as the list knows.
        parts = [e.name]
        if e.kind == "city":
            parts.append(self.regions.get((e.country, e.admin1)))
        if e.kind != "country":
            parts.append(self.countries.get(e.country))
        return ", ".join(dict.fromkeys(p for p in parts if p))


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


def _fingerprint(chosen: dict[str, int | None]) -> str:
    return hashlib.sha256(json.dumps(chosen, sort_keys=True).encode()).hexdigest()


def locate_places(conn: sqlite3.Connection, entries=None) -> Counter:
    # One row in place_coords for every kept place. Runs in the caller's transaction.
    chosen = choices.load()
    for statement in SCHEMA:
        conn.execute(statement)
    try:
        index = Index(gazetteer.load() if entries is None else entries)
    except gazetteer.PlacesMissing:
        index = None
    conn.execute("INSERT INTO place_lookup VALUES (1, ?, ?)",
                 (gazetteer.SHA256 if index else None, _fingerprint(chosen)))
    if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'place_candidates'").fetchone():
        return Counter()
    kept = conn.execute(
        "SELECT name, label FROM place_candidates WHERE kept = 1 ORDER BY name").fetchall()
    found = {name: locate(name, label, index) if index else (NO_LIST, 0, None)
             for name, label in kept}
    by, ranked = _decide(conn, found, chosen, index) if index else ({}, {})
    counts: Counter = Counter()
    for name, (status, matches, e) in found.items():
        counts[status] += 1
        conn.execute(
            "INSERT INTO place_coords (place, status, matches, geonameid, kind, lat, lon, country,"
            " admin1, chosen_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (name, status, matches, *((e.geonameid, e.kind, e.lat, e.lon, e.country, e.admin1,
                                       by.get(name, "lookup")) if e else (None,) * 7)))
    for name, options in ranked.items():
        conn.executemany(
            "INSERT INTO place_options VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(name, n, r.entry.geonameid, index.described(r.entry), r.entry.kind,
              r.entry.population, r.score) for n, r in enumerate(options, 1)])
        # Places it is only another name for, to offer and not to weigh: "sudbury" is Greater Sudbury.
        weighed = {r.entry.geonameid for r in options}
        extra = sorted((e for i, e in index.other.get(key(name), {}).items() if i not in weighed),
                       key=lambda e: (-e.population, e.geonameid))
        conn.executemany(
            "INSERT INTO place_options VALUES (?, ?, ?, ?, ?, ?, NULL)",
            [(name, n, e.geonameid, index.described(e), e.kind, e.population)
             for n, e in enumerate(extra, len(options) + 1)])
    return counts


def _decide(conn: sqlite3.Connection, found: dict, chosen: dict,
            index: Index) -> tuple[dict, dict]:
    # Settles names in `found`: the owner's choices first, since they are evidence for the rest.
    # Returns how each was chosen, unless by one match, and each name's options in order.
    by = {}
    for name in found:
        if name in chosen:
            e = index.by_id.get(chosen[name])
            if chosen[name] is None:
                found[name] = SET_ASIDE, found[name][1], None
            elif e:                     # an id the list no longer has is asked about again
                found[name], by[name] = (PLACED, max(1, found[name][1]), e), "owner"
    # Only what is certain counts as evidence, never another guess.
    known = choose.evidence(conn, index, {n: e for n, (_, _, e) in found.items() if e})
    ranked = {}
    for name, (status, matches, e) in list(found.items()):
        options = index.matches(name)
        if key(name) in KNOWN:
            options = [index.by_id[KNOWN[key(name)]],
                       *(o for o in options if o.geonameid != KNOWN[key(name)])]
        if not options:
            continue
        pick, ranked[name] = choose.choose(name, options, known)
        if status == AMBIGUOUS and pick:
            found[name], by[name] = (PLACED, matches, pick), "evidence"
    return by, ranked


def waiting(conn: sqlite3.Connection) -> bool:
    # Whether looking the places up again could change anything: a new list, or a new choice.
    tables = {name for (name,) in conn.execute("SELECT name FROM sqlite_master")}
    if "place_candidates" not in tables or not conn.execute(
            "SELECT 1 FROM place_candidates WHERE kept = 1 LIMIT 1").fetchone():
        return False
    if not {"place_lookup", "place_coords"} <= tables:
        return True
    used = conn.execute("SELECT list, choices FROM place_lookup").fetchone()
    return used is None or tuple(used) != (gazetteer.SHA256, _fingerprint(choices.load()))


def look_up_again(conn: sqlite3.Connection) -> Counter:
    # The lookup alone: nothing else in the graph changes, so nothing built on it is out of date.
    entries = gazetteer.load()      # before anything is dropped
    conn.execute("SELECT 1 FROM place_candidates LIMIT 1")
    conn.isolation_level = None
    conn.execute("BEGIN IMMEDIATE")
    try:
        drop_positions(conn)
        counts = locate_places(conn, entries)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return counts


def format_counts(counts: Counter) -> list[str]:
    if counts[NO_LIST]:
        return [f"places on the map               0   (the place list isn't here: `{gazetteer.FETCH}`,"
                f" then `{LOCATE}`)"]
    lines = [f"places on the map          {counts[PLACED]:>6,}"]
    for status, why in ((AMBIGUOUS, f"could be more than one place: `{ASK}`"),
                        (SET_ASIDE, "you said it is none of the places it could be"),
                        ("not_in_list", "not in the place list"),
                        ("a_building", "a building, which the list doesn't hold"),
                        ("too_large", "too large for one point")):
        if counts[status]:
            lines.append(f"  not on it                {counts[status]:>6,}   ({why})")
    return lines
