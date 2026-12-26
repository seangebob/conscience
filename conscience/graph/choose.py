# M3.4: which of several places a name means, from its size, where home is and what is named beside
# it. Too close to call is an answer: a wrong pin looks certain, and the owner can be asked.

import math
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import phonenumbers

from conscience.graph import locate
from conscience.resolve.handles import PHONE

# Scores are in powers of ten: 1 is worth as much as ten times the people.
MARGIN = 1.0           # the best must lead by this to be placed
COUNTRY = 0.5          # in the owner's home country
NEAR = 0.5             # beside the owner's home city, fading with distance
BESIDE = 2.0           # among the places named in the same conversations, fading the same way
OTHER_NAME = 2.0       # taken off when picking a place this is only another name for
REGION = 0.5           # taken off a region or country, whose people mostly live somewhere else in it
FADE_KM = 500          # the distance over which nearness falls to about a third
FEWEST = 1_000         # people; the list has 0 where it doesn't know
BESIDE_SECONDS = 86_400  # a day either way is the same conversation
ENOUGH_DAYS = 3        # days with a place named beside it before that counts in full


@dataclass(frozen=True)
class Evidence:
    country: str | None = None      # the owner's, two letters
    home: object | None = None      # the Entry for the city they most likely live in
    home_names: frozenset = frozenset()   # what they call it
    # name -> ([(a certain place named beside it, how often)], on how many days)
    beside: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Ranked:
    entry: object
    score: float
    reasons: tuple[str, ...]        # for the owner: no message text, nobody's name
    doubt: float = 0.0              # what it scores against a rival: OTHER_NAME isn't taken off


def _near(e, place) -> float:
    # 1 at the place itself, about a third at FADE_KM. A region's own point can be far from its cities.
    if e.kind == "region" and (e.country, e.admin1) == (place.country, place.admin1):
        return 1.0
    return math.exp(-locate.km(e, place) / FADE_KM)


def _rank(name: str, e, evidence: Evidence) -> Ranked:
    score, reasons = math.log10(max(e.population, FEWEST)), []
    if e.kind != "city":
        score -= REGION
    other_name = locate.key(e.name) != locate.key(name)
    if other_name:
        reasons.append("only another name for it")
    if evidence.country and e.country == evidence.country:
        score += COUNTRY
        reasons.append("in your home country")
    if evidence.home and name not in evidence.home_names:    # a name is no evidence for itself
        near = _near(e, evidence.home)
        score += NEAR * near
        if near >= 0.5:
            reasons.append("close to home")
    places, days = evidence.beside.get(name, ((), 0))
    if places:
        near = sum(n * _near(e, p) for p, n in places) / sum(n for _, n in places)
        score += BESIDE * near * min(1.0, days / ENOUGH_DAYS)
        if near >= 0.5:
            reasons.append("close to places named in the same conversations")
    return Ranked(e, score - OTHER_NAME * other_name, tuple(reasons), score)


def lead(ranked) -> float | None:
    # How far the best is ahead of every place it isn't, or None with no such place. Another name
    # makes a place harder to pick, not easier to rule out: "Odessa" is in Texas, and in Ukraine.
    rivals = [r.doubt for r in ranked
              if locate.km(r.entry, ranked[0].entry) > locate.SAME_PLACE_KM]
    return ranked[0].score - max(rivals) if rivals else None


def choose(name: str, candidates, evidence: Evidence):
    # (the entry, or None when it is too close to call; every candidate, best first)
    ranked = sorted((_rank(name, e, evidence) for e in candidates),
                    key=lambda r: (-r.score, r.entry.geonameid))
    if not ranked:
        return None, []
    ahead = lead(ranked)
    if ahead is not None and ahead < MARGIN:
        return None, ranked
    same = [r for r in ranked
            if locate.km(r.entry, ranked[0].entry) <= locate.SAME_PLACE_KM]
    # Moscow the region and Moscow the city are one place: the city is the point people mean.
    cities = [r for r in same if r.entry.kind == "city"]
    return (cities or same)[0].entry, ranked


def _country(value: str, hint: str | None) -> str | None:
    # A number's own country, else the one Messages recorded: +1 alone could be Canada or the US.
    try:
        code = phonenumbers.region_code_for_number(phonenumbers.parse(value, None))
    except phonenumbers.NumberParseException:
        code = None
    return code if code and code.isalpha() else hint


def home_country(conn: sqlite3.Connection) -> str | None:
    # The owner's own number, else where more than half of the numbers they write to are from.
    numbers: dict[int, dict] = {0: {}, 1: {}}
    for value, hint, is_self in conn.execute(
            "SELECT k.value, h.region, h.is_self FROM handle_keys k JOIN handles h"
            " ON h.id = k.handle_id WHERE k.kind = ? ORDER BY h.id", (PHONE,)):
        numbers[is_self].setdefault(value, _country(value, hint))
    for is_self in (1, 0):
        counts = Counter(c for c in numbers[is_self].values() if c)
        if counts:
            country, n = counts.most_common(1)[0]
            return country if n * 2 > counts.total() else None
    return None


def evidence(conn: sqlite3.Connection, index, placed: dict) -> Evidence:
    # What the messages say about where names are, from the places already certain: {name: Entry}.
    country = home_country(conn)
    mentions: Counter = Counter()
    for name, n in conn.execute("SELECT name, mentions FROM place_candidates WHERE kept = 1"):
        e = placed.get(name)
        if e and e.kind == "city" and e.country == country:
            mentions[e.geonameid] += n
    home_id = max(mentions, key=lambda i: (mentions[i], -i), default=None)
    at_home = {n: e for n, e in placed.items() if e.geonameid == home_id}
    home = next(iter(at_home.values()), None)

    # Home is left out: someone in Toronto names Toronto beside everything, so it says nothing.
    counts, days = defaultdict(Counter), defaultdict(set)
    for name, other, day in conn.execute(
            "SELECT a.name, b.name, ma.ts_unix / 86400 FROM place_mentions a"
            " JOIN place_candidates c ON c.name = a.name AND c.kept = 1"
            " JOIN messages ma ON ma.id = a.message_id"
            " JOIN messages mb ON mb.chat_id = ma.chat_id"
            "  AND mb.ts_unix BETWEEN ma.ts_unix - ? AND ma.ts_unix + ?"
            " JOIN place_mentions b ON b.message_id = mb.id AND b.name != a.name"
            " GROUP BY a.name, b.name, a.message_id", (BESIDE_SECONDS, BESIDE_SECONDS)):
        if other in placed and other not in at_home:
            counts[name][other] += 1
            days[name].add(day)
    return Evidence(country, home, frozenset(at_home), {
        name: (tuple((placed[o], n) for o, n in sorted(c.items())), len(days[name]))
        for name, c in counts.items()})
