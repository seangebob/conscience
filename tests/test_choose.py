# M3.4: a name is placed only on clear evidence. The expected answers in tests/fixtures/meant*.tsv
# were written before the scoring, by one person's judgement, on public names only.

from pathlib import Path

import pytest

from conscience.graph import build, choices, choose, gazetteer, locate
from conscience.graph.gazetteer import Entry
from conscience.resolve.contacts import load_contacts
from conscience.resolve.handles import resolve_handles
from conscience.resolve.people import build_people
from tests.fixtures.memdb import T0, add_chat, add_handle, add_message, memory_db

FIXTURES = Path(__file__).parent / "fixtures"
DAY = 86_400
ME, FRIEND = "+16135550123", "+14165550123"
AMERICAN, AUSTRALIAN = "+12125550123", "+61491570006"


@pytest.fixture(scope="module")
def index():
    return locate.Index(gazetteer.load(FIXTURES / "places.tsv.gz"))


def one(index, name):
    return locate.locate(name, "GPE", index)[2]


# --- the evaluation -------------------------------------------------------------------------

def rows(file):
    lines = [line.split("\t") for line in (FIXTURES / file).read_text().splitlines()
             if not line.startswith("#")]
    return lines[0], lines[1:]


def is_meant(e, meant):
    # "GB" is anywhere in it, "MX.00" the country itself, "CA.08" that region or a city in it.
    country, _, admin1 = meant.partition(".")
    return e.country == country and (
        not admin1 or (e.kind == "country" if admin1 == "00" else e.admin1 == admin1))


def evaluate(index):
    # group -> how many of each outcome, and the names placed that shouldn't have been.
    homes = {"Ontario": one(index, "toronto"), "England": one(index, "leeds"),
             "Texas": one(index, "houston"), "Australia": one(index, "brisbane"),
             "India": one(index, "delhi")}
    head, names = rows("meant.tsv")
    group = {row[1]: row[0] for row in names}
    cases = [(row[1], home, "", meant) for row in names for home, meant in zip(head[2:], row[2:])]
    cases += [tuple(row) for row in rows("meant_beside.tsv")[1]]
    counts, elsewhere, unsure = {}, [], []
    for name, home, beside, meant in cases:
        near = [e for e in (one(index, b) for b in beside.split(",") if b) if e != homes[home]]
        known = choose.Evidence(homes[home].country, homes[home], frozenset(),
                                {name: (tuple((e, 1) for e in near), choose.ENOUGH_DAYS)}
                                if near else {})
        pick, _ = choose.choose(name, index.matches(name), known)
        if pick is None:
            outcome = "asked, rightly" if meant == "ask" else "asked, needlessly"
        elif meant == "ask":
            outcome = "placed, should ask"
            unsure.append((name, home, beside))
        elif is_meant(pick, meant):
            outcome = "placed, rightly"
        else:
            outcome = "placed, elsewhere"
            elsewhere.append((name, home, beside))
        tally = counts.setdefault(group[name], {})
        tally[outcome] = tally.get(outcome, 0) + 1
    return counts, elsewhere, unsure


def test_no_name_is_placed_somewhere_it_does_not_mean(index):
    counts, elsewhere, unsure = evaluate(index)
    assert elsewhere == []
    # docs/design.md gives these. A change here is a change in how often it is wrong.
    assert counts == {
        "tune": {"placed, rightly": 45, "asked, rightly": 46, "asked, needlessly": 18,
                 "placed, should ask": 3},
        "held": {"placed, rightly": 95, "asked, rightly": 82, "asked, needlessly": 89,
                 "placed, should ask": 4},
        "fresh": {"placed, rightly": 40, "asked, rightly": 88, "asked, needlessly": 62,
                  "placed, should ask": 5}}
    assert {name for name, _, _ in unsure} == {
        "paris", "windsor", "sydney", "naples", "alexandria", "delta", "lagos"}


# --- the rule -------------------------------------------------------------------------------

def entry(number, population, lat=0.0, lon=0.0, country="AA", *, kind="city", name="Here",
          admin1="1", other=()):
    return Entry(number, kind, name, lat, lon, country, admin1, population, other)


def test_the_best_must_be_ten_times_as_likely():
    small, near_enough, far_enough = entry(1, 10_000), entry(2, 99_000, 40), entry(3, 101_000, 40)
    assert choose.choose("here", [small, near_enough], choose.Evidence())[0] is None
    assert choose.choose("here", [small, far_enough], choose.Evidence())[0] == far_enough


def test_home_alone_never_settles_a_name_between_equals():
    # At home, against one just as large on the other side of the world.
    home, away = entry(1, 50_000, country="CA"), entry(2, 50_000, 60, 170, "NZ")
    known = choose.Evidence("CA", entry(9, 1_000_000, 1.0, country="CA"))
    pick, ranked = choose.choose("here", [away, home], known)
    assert pick is None and ranked[0].entry == home
    assert ranked[0].reasons == ("in your home country", "close to home")


def test_london_follows_the_places_named_with_it(index):
    ontario = choose.Evidence("CA", one(index, "toronto"))
    pick, ranked = choose.choose("london", index.matches("london"), ontario)
    assert pick is None and len(ranked) == 2
    beside = ((one(index, "guelph"), 1),)
    enough = choose.Evidence(ontario.country, ontario.home,
                             beside={"london": (beside, choose.ENOUGH_DAYS)})
    pick, ranked = choose.choose("london", index.matches("london"), enough)
    assert (pick.country, pick.admin1) == ("CA", "08")
    assert "close to places named in the same conversations" in ranked[0].reasons
    once = choose.Evidence(ontario.country, ontario.home, beside={"london": (beside, 1)})
    assert choose.choose("london", index.matches("london"), once)[0] is None


def test_another_name_is_hard_to_pick_but_still_casts_doubt():
    called, also = entry(1, 100_000), entry(2, 2_000_000, 50, name="There", other=("Here",))
    pick, ranked = choose.choose("here", [called, also], choose.Evidence())
    assert pick is None and ranked[0].entry == called
    assert choose.lead(ranked) < 0


def test_a_region_and_its_city_are_one_place_and_the_city_is_used():
    region, city = entry(1, 13_000_000, kind="region"), entry(2, 1_000_000, 0.1)
    assert choose.choose("here", [region, city], choose.Evidence())[0] == city


def test_one_candidate_and_none(index):
    toronto = one(index, "toronto")
    pick, ranked = choose.choose("toronto", [toronto], choose.Evidence("CA", toronto))
    assert pick == toronto and len(ranked) == 1 and choose.lead(ranked) is None
    assert choose.choose("nowhere", [], choose.Evidence()) == (None, [])


# --- what the messages say ------------------------------------------------------------------

@pytest.fixture
def mem(tmp_path):
    return memory_db(tmp_path / "memory.db")


def people(conn, *numbers, me=None):
    for raw in numbers:
        add_handle(conn, raw)
    if me:
        add_handle(conn, me, is_self=1)
    resolve_handles(conn, default_region="CA")
    load_contacts(conn, [], region="CA")
    build_people(conn)


def name_places(conn, said):
    # {name: [message, ...]}, each kept.
    from conscience.graph.ner import SCHEMA

    for statement in SCHEMA:
        conn.execute(statement)
    for name, messages in said.items():
        conn.execute("INSERT INTO place_candidates VALUES (?, 'GPE', ?, ?, 1, ?, ?, ?, 0, 0, 1,"
                     " NULL)", (name, *(len(messages),) * 5))
        conn.executemany("INSERT INTO place_mentions VALUES (?, ?)", [(name, m) for m in messages])


def test_home_is_the_country_of_the_owner_s_own_number(mem):
    people(mem, AMERICAN, "+12125550124", me=ME)
    assert choose.home_country(mem) == "CA"


def test_without_it_home_is_where_most_numbers_are_from(tmp_path):
    most, tied = memory_db(tmp_path / "most.db"), memory_db(tmp_path / "tied.db")
    people(most, AUSTRALIAN, AMERICAN, "+61491570156")
    people(tied, AUSTRALIAN, AMERICAN)
    assert choose.home_country(most) == "AU"
    assert choose.home_country(tied) is None


def test_the_home_city_is_the_one_named_most_in_the_home_country(mem, index):
    people(mem, FRIEND, me=ME)
    said = [add_message(mem, sender=FRIEND, counterpart=FRIEND, ts=T0 + i) for i in range(9)]
    name_places(mem, {"berlin": said, "guelph": said[:3], "toronto": said[:4]})
    placed = {n: one(index, n) for n in ("berlin", "guelph", "toronto")}
    known = choose.evidence(mem, index, placed)
    assert known.home == placed["toronto"] and known.home_names == {"toronto"}


def test_only_other_certain_places_in_the_same_conversation_count(mem, index):
    people(mem, FRIEND, me=ME)
    room, other = add_chat(mem, [FRIEND]), add_chat(mem, [FRIEND])
    at = lambda ts, chat=room: add_message(  # noqa: E731
        mem, sender=FRIEND, chat_kind="group", ts=ts, chat_id=chat)
    london = [at(T0 + d * 7 * DAY) for d in range(3)]
    name_places(mem, {
        "london": london,
        "guelph": [at(T0 + 60), at(T0 + 7 * DAY - 60)],
        "toronto": [at(T0 + d * 7 * DAY + 5) for d in range(9)],     # home: named beside everything
        "leeds": [at(T0 + 60, other), at(T0 + 3 * DAY)],             # another chat, another week
        "paris": [at(T0 + 90)]})                                     # not certain itself
    placed = {n: one(index, n) for n in ("guelph", "toronto", "leeds")}
    known = choose.evidence(mem, index, placed)
    assert known.home == placed["toronto"]
    assert known.beside["london"] == (((placed["guelph"], 2),), 2)


def test_the_graph_places_london_only_once_the_conversations_settle_it(
        mem, index, monkeypatch):
    monkeypatch.setattr(choices, "load", lambda path=None: {})
    people(mem, FRIEND, me=ME)
    direct = add_chat(mem, [FRIEND], kind="direct")
    at = lambda ts: add_message(  # noqa: E731
        mem, sender=FRIEND, counterpart=FRIEND, ts=ts, chat_id=direct)
    london, guelph = ([at(T0 + d * 7 * DAY + i) for d in range(3)] for i in (0, 60))
    name_places(mem, {"london": london, "guelph": guelph,
                      "toronto": [at(T0 + 100 * DAY + d) for d in range(5)]})
    entries = list(index.by_id.values())
    found = lambda: tuple(mem.execute(  # noqa: E731
        "SELECT status, country, chosen_by FROM place_coords WHERE place = 'london'").fetchone())
    build.build_graph(mem, entries=entries)
    assert found() == ("placed", "CA", "evidence")
    mem.execute("DELETE FROM place_mentions WHERE name = 'guelph' AND message_id != ?", guelph[:1])
    build.build_graph(mem, entries=entries)
    assert found() == ("ambiguous", None, None)
