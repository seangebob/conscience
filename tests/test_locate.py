# M3.3: a place is put on the map only when its name can mean one place.

import sqlite3

import pytest

from conscience import __main__ as cli
from conscience.graph import build, gazetteer, locate, verify
from conscience.graph.gazetteer import Entry
from conscience.resolve.contacts import load_contacts
from conscience.resolve.handles import resolve_handles
from conscience.resolve.people import build_people
from tests.fixtures.memdb import T0, add_handle, add_message, memory_db
from tests.fixtures.story import places

ADA, ME = "+16135550123", "+16135550199"
CHECK = "every place has a position or a reason"


def entry(*fields, alternates=()):
    return Entry(*fields, alternates)


ENTRIES = [
    entry(6167865, "city", "Toronto", 43.70, -79.42, "CA", "08", 2_600_000, alternates=("Tarana", "多伦多")),
    entry(6077243, "city", "Montréal", 45.51, -73.59, "CA", "10", 1_600_000, alternates=("Montreal",)),
    entry(2643743, "city", "London", 51.51, -0.13, "GB", "ENG", 8_900_000),
    entry(6058560, "city", "London", 42.98, -81.23, "CA", "08", 380_000),
    entry(1880252, "city", "Singapore", 1.29, 103.85, "SG", "", 5_600_000),
    entry(1880251, "country", "Singapore", 1.37, 103.80, "SG", "", 5_600_000),
    entry(6176823, "city", "Waterloo", 43.47, -80.52, "CA", "08", 100_000),
    entry(4671654, "city", "Austin", 30.27, -97.74, "US", "TX", 960_000, alternates=("Waterloo",)),
    entry(4996248, "city", "Holland", 42.79, -86.11, "US", "MI", 33_742),
    entry(2750405, "country", "The Netherlands", 52.25, 5.75, "NL", "", 17_000_000, alternates=("Holland",)),
    entry(3029748, "city", "Bruges", 44.88, -0.61, "FR", "75", 12_650),
    entry(2800931, "city", "Brugge", 51.21, 3.22, "BE", "VLG", 118_000, alternates=("Bruges",)),
    entry(5128638, "region", "New York", 43.00, -75.50, "US", "NY", 19_000_000),
    entry(5128581, "city", "New York City", 40.71, -74.01, "US", "NY", 8_800_000, alternates=("New York",)),
    entry(5368361, "city", "Los Angeles", 34.05, -118.24, "US", "CA", 3_900_000),
    entry(5391959, "city", "San Francisco", 37.77, -122.42, "US", "CA", 860_000),
    entry(4140963, "city", "Washington", 38.90, -77.04, "US", "DC", 600_000),
    entry(2635167, "country", "United Kingdom", 54.76, -2.70, "GB", "", 66_000_000),
    entry(6252001, "country", "United States", 39.76, -98.50, "US", "", 327_000_000),
    entry(6324729, "city", "St. John's", 47.56, -52.71, "CA", "05", 100_000),
]


@pytest.fixture(scope="module")
def index():
    return locate.Index(ENTRIES)


@pytest.mark.parametrize("name, wanted", [
    ("toronto", 6167865), ("montreal", 6077243), ("montréal", 6077243), ("多伦多", 6167865),
    ("st johns", 6324729), ("st. john’s", 6324729),
    ("waterloo", 6176823),              # Austin's old name doesn't count against it
    ("singapore", 1880252),             # the country and the city are one place; the city's point
    ("new york", 5128581), ("ny", 5128581), ("la", 5368361), ("sf", 5391959), ("dc", 4140963),
    ("uk", 2635167), ("us", 6252001), ("usa", 6252001), ("u.s", 6252001),
])
def test_a_name_that_means_one_place_is_placed(index, name, wanted):
    status, _, entry = locate.locate(name, "GPE", index)
    assert (status, entry.geonameid) == (locate.PLACED, wanted)


@pytest.mark.parametrize("name, label, status, matches", [
    ("london", "GPE", "ambiguous", 2),  # never the larger one
    ("holland", "GPE", "ambiguous", 2),  # a town, and another name for a far larger place
    ("bruges", "GPE", "ambiguous", 2),   # a small town never wins a name from a larger place
    ("atlantis", "GPE", "not_in_list", 0),
    ("the airport", "FAC", "a_building", 0),
    ("toronto", "FAC", "a_building", 0),
    ("eu", "GPE", "too_large", 0),
    ("...", "GPE", "not_in_list", 0),
])
def test_any_other_name_says_why_it_has_no_position(index, name, label, status, matches):
    assert locate.locate(name, label, index) == (status, matches, None)


def test_every_short_name_the_filter_allows_is_settled_here():
    from conscience.graph.ner import SHORT_ALLOWED

    assert SHORT_ALLOWED <= set(locate.KNOWN) | locate.TOO_LARGE


@pytest.fixture
def mem(tmp_path):
    conn = memory_db(tmp_path / "memory.db")
    add_handle(conn, ME, is_self=1)
    add_handle(conn, ADA)
    ids = [add_message(conn, sender=ADA, counterpart=ADA, ts=T0 + i) for i in range(3)]
    resolve_handles(conn, default_region="CA")
    load_contacts(conn, [], region="CA")
    build_people(conn)
    places(conn, ids)
    return conn


def finding(conn):
    return {f.name: f for f in verify.run_checks(conn)}[CHECK]


def test_the_graph_places_each_kept_place(mem):
    report = build.build_graph(mem, entries=ENTRIES)
    row = mem.execute("SELECT place, status, geonameid, lat, lon, chosen_by FROM place_coords")
    assert [tuple(r) for r in row] == [("toronto", "placed", 6167865, 43.70, -79.42, "lookup")]
    assert finding(mem).ok
    printed = build.format_report(report)
    assert "places on the map" in printed and "toronto" not in printed.lower()


def test_without_the_list_the_graph_is_built_and_says_what_to_fetch(mem):
    report = build.build_graph(mem)
    assert report["place_nodes"] == 1
    assert mem.execute("SELECT status FROM place_coords").fetchone()[0] == "no_list"
    found = finding(mem)
    assert not found.ok and found.advisory and gazetteer.FETCH in found.fix
    printed = build.format_report(report)
    assert gazetteer.FETCH in printed and locate.LOCATE in printed and "{" not in printed


def test_a_place_left_out_without_a_reason_fails(mem):
    build.build_graph(mem, entries=ENTRIES)
    mem.execute("DELETE FROM place_coords")
    found = finding(mem)
    assert not found.ok and not found.advisory


def test_a_position_for_a_place_no_longer_kept_fails(mem):
    build.build_graph(mem, entries=ENTRIES)
    mem.execute("UPDATE place_candidates SET kept = 0, rejected_for = 'too_rare'")
    assert not finding(mem).ok


def test_a_graph_from_before_the_lookup_is_asked_to_run_again(mem):
    build.build_graph(mem, entries=ENTRIES)
    mem.execute("DROP TABLE place_coords")
    found = finding(mem)
    assert found.advisory and "places --locate" in found.fix


def test_the_table_refuses_a_position_without_a_place_and_the_reverse(mem):
    build.build_graph(mem, entries=ENTRIES)
    for change in ("status = 'ambiguous'", "lat = NULL", "lat = 91"):
        with pytest.raises(sqlite3.IntegrityError):
            mem.execute(f"UPDATE place_coords SET {change}")


def test_the_places_command_shows_where_each_one_is(mem, monkeypatch, capsys):
    build.build_graph(mem, entries=ENTRIES)
    monkeypatch.setattr("conscience.db.open_memory", lambda path: mem)
    assert cli.cmd_places(40, False) == 0
    printed = capsys.readouterr().out
    assert "  Toronto" in printed and "(worked out)" not in printed


def test_looking_up_again_changes_only_the_positions(mem, monkeypatch):
    build.build_graph(mem)
    assert locate.waiting(mem)
    before = [tuple(r) for r in mem.execute("SELECT * FROM nodes")]
    monkeypatch.setattr(gazetteer, "load", lambda: ENTRIES)
    assert locate.look_up_again(mem)["placed"] == 1
    assert not locate.waiting(mem)
    assert [tuple(r) for r in mem.execute("SELECT * FROM nodes")] == before


def test_a_graph_from_before_the_lookup_is_waiting(mem):
    build.build_graph(mem, entries=ENTRIES)
    assert not locate.waiting(mem)
    mem.execute("DROP TABLE place_coords")
    assert locate.waiting(mem)


def test_looking_up_without_the_list_keeps_the_positions_there_are(mem):
    build.build_graph(mem, entries=ENTRIES)
    with pytest.raises(gazetteer.PlacesMissing):
        locate.look_up_again(mem)
    assert mem.execute("SELECT status FROM place_coords").fetchone()[0] == "placed"
