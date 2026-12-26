# The place list: cut from GeoNames' files, fetched once, pinned by hash. Nothing here downloads.

import gzip
import hashlib
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from conscience.graph import gazetteer, locate

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_places  # noqa: E402
import fetch_places  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "places.tsv.gz"


# --- reading it ----------------------------------------------------------------------------

def found(name, **fields):
    return [e for e in gazetteer.load(FIXTURE) if e.name == name
            and all(getattr(e, k) == v for k, v in fields.items())]


def test_the_rows_are_read_as_places():
    (toronto,) = found("Toronto")
    assert (toronto.kind, toronto.country, toronto.admin1) == ("city", "CA", "08")
    assert toronto.lat == pytest.approx(43.7, abs=0.1) and toronto.lon == pytest.approx(-79.4, abs=0.1)
    assert toronto.population > 2_000_000 and "Торонто" in toronto.alternates


def test_a_name_that_is_several_places_is_several_rows():
    assert {e.country for e in found("London")} >= {"GB", "CA"}
    assert {(e.kind, e.country) for e in found("Georgia")} == {("region", "US"), ("country", "GE")}
    assert {(e.kind, e.country) for e in found("Ontario")} == {("region", "CA"), ("city", "US")}
    assert {e.kind for e in found("Singapore")} == {"country", "city"}


def test_countries_and_regions_have_their_everyday_names():
    assert found("United Kingdom", kind="country") and found("England", kind="region")
    # The full dump's own name is still there to match.
    assert any("Great Britain" in name for name in found("United Kingdom")[0].alternates)


def test_the_short_names_settled_by_hand_are_the_right_places():
    by_id = {e.geonameid: (e.name, e.country) for e in gazetteer.load(FIXTURE)}
    assert {short: by_id[number] for short, number in locate.KNOWN.items()} == {
        "ny": ("New York City", "US"), "new york": ("New York City", "US"),
        "la": ("Los Angeles", "US"), "sf": ("San Francisco", "US"), "dc": ("Washington", "US"),
        "uk": ("United Kingdom", "GB"), "us": ("United States", "US"),
        "usa": ("United States", "US")}


@pytest.mark.parametrize("name", ["Elmira", "Truro", "Bathurst"])
def test_a_small_town_keeps_a_city_s_name_from_looking_certain(name):
    # In Canada each is a town under 15,000, and the city of that name is in another country.
    assert "CA" in {e.country for e in found(name)}
    assert locate.locate(name.lower(), "GPE", locate.Index(gazetteer.load(FIXTURE)))[0] == locate.AMBIGUOUS


def test_every_row_is_complete():
    for e in gazetteer.load(FIXTURE):
        assert e.kind in gazetteer.KINDS and e.name and len(e.country) == 2
        assert -90 <= e.lat <= 90 and -180 <= e.lon <= 180 and e.population >= 0
        assert e.name not in e.alternates and "" not in e.alternates


def test_a_file_with_other_columns_is_refused(tmp_path):
    other = tmp_path / "other.tsv.gz"
    other.write_bytes(gzip.compress(b"id\tname\n1\tToronto\n"))
    with pytest.raises(ValueError, match="columns"):
        gazetteer.load(other)


# --- the pin -------------------------------------------------------------------------------

@pytest.fixture
def pinned(tmp_path, monkeypatch):
    # The fixture as if it were the pinned list, not fetched yet.
    data = FIXTURE.read_bytes()
    monkeypatch.setattr(gazetteer, "PLACES_DIR", tmp_path / "places")
    monkeypatch.setattr(gazetteer, "SIZE", len(data))
    monkeypatch.setattr(gazetteer, "SHA256", hashlib.sha256(data).hexdigest())
    return data


def test_problems_says_what_is_wrong(pinned):
    file = gazetteer.path()
    assert "missing" in gazetteer.problems()[0]
    file.parent.mkdir()
    file.write_bytes(pinned[:-1])
    assert "bytes" in gazetteer.problems()[0]
    file.write_bytes(pinned[:-1] + bytes([pinned[-1] ^ 1]))
    assert "hash" in gazetteer.problems()[0]
    file.write_bytes(pinned)
    assert gazetteer.problems() == [] and len(gazetteer.load()) > 20


def test_the_pinned_list_is_not_read_unless_it_matches(pinned):
    with pytest.raises(gazetteer.PlacesMissing, match="fetch_places.py"):
        gazetteer.load()
    gazetteer.path().parent.mkdir()
    gazetteer.path().write_bytes(pinned + b"x")
    with pytest.raises(gazetteer.PlacesMissing, match="bytes"):
        gazetteer.load()


def test_the_pin_is_filled_in():
    assert gazetteer.SIZE > 1_000_000 and len(gazetteer.SHA256) == 64
    assert gazetteer.URL.startswith("https://github.com/seangebob/conscience/releases/")
    assert gazetteer.URL.endswith(gazetteer.NAME)


# --- fetching it ---------------------------------------------------------------------------

def curl_that_brings(data, calls):
    def run(command, check):
        calls.append(command)
        Path(command[command.index("--output") + 1]).write_bytes(data)
    return run


def test_the_list_is_fetched_once_and_checked(pinned, monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, "run", curl_that_brings(pinned, calls))
    assert "verified" in fetch_places.fetch() and gazetteer.problems() == []
    assert calls[0][-1] == gazetteer.URL                 # the address alone: nothing about you
    assert "already present" in fetch_places.fetch() and len(calls) == 1


def test_a_download_that_does_not_match_installs_nothing(pinned, monkeypatch):
    monkeypatch.setattr(subprocess, "run", curl_that_brings(pinned + b"x", []))
    with pytest.raises(SystemExit, match="Nothing was installed"):
        fetch_places.fetch()
    assert list(gazetteer.PLACES_DIR.iterdir()) == []


# --- cutting it from GeoNames ----------------------------------------------------------------

def geoname(number, name, code, country="CA", admin1="08", lat="43.7", lon="-79.4", population="100"):
    row = [number, name, name, "", lat, lon, code[0], code, country, "", admin1] + [""] * 3 + [population]
    return "\t".join(row + [""] * 4)


def other_name(number, language, name, historic="", until=""):
    return "\t".join(["9", number, language, name, "", "", "", historic, "", until])


@pytest.fixture
def source(tmp_path):
    folder = tmp_path / "geonames"
    folder.mkdir()
    everything = [
        geoname("30", "Smalltown", "PPL"), geoname("20", "Province of Ontario", "ADM1"),
        geoname("10", "Dominion of Canada", "PCLI", admin1="00"), geoname("40", "Ghost Town", "PPLQ"),
        geoname("50", "Tiny Creek", "STM"), geoname("60", "Bigtown", "PPL", population="")]
    names = [
        other_name("30", "en", "Smallton"), other_name("30", "ja", "東京"), other_name("30", "fr", "Pétiteville"),
        other_name("30", "link", "https://example.com/smalltown"), other_name("30", "iata", "SML"),
        other_name("30", "post", "K1A 0B1"), other_name("30", "en", "Oldtown", historic="1"),
        other_name("30", "en", "Formertown", until="1990"), other_name("30", "abbr", "ST"),
        other_name("30", "abbr", "SMT"), other_name("30", "en", "Smalltown"), other_name("50", "en", "Creek")]

    def write(everything=everything, names=names):
        for archive, lines in (("cities15000", [r for r in everything if r[:2] in ("30", "40", "60")]),
                               ("allCountries", everything), ("alternateNamesV2", names)):
            with zipfile.ZipFile(folder / f"{archive}.zip", "w") as z:
                z.writestr(f"{archive}.txt", "\n".join(lines) + "\n")
        (folder / "admin1CodesASCII.txt").write_text("CA.08\tOntario\tOntario\t20\n")
        country = ["CA", "CAN", "124", "CA", "Canada"] + [""] * 11 + ["10"]
        gone = ["AN", "ANT", "530", "NT", "Netherlands Antilles"] + [""] * 11 + ["99"]
        (folder / "countryInfo.txt").write_text(
            "#ISO\tISO3\n" + "\t".join(country) + "\n" + "\t".join(gone) + "\n")
        return folder

    write()
    write.everything = everything
    return write


def built(folder, out):
    assert build_places.main(["--source", str(folder), "--out", str(out)]) == 0
    return {e.name: e for e in gazetteer.load(out)}


def test_the_build_keeps_cities_regions_and_countries(source, tmp_path, capsys):
    out = tmp_path / "places.tsv.gz"
    places = built(source(), out)
    assert {name: e.kind for name, e in places.items()} == {
        "Smalltown": "city", "Bigtown": "city", "Ontario": "region", "Canada": "country"}
    assert places["Canada"].alternates == ("Dominion of Canada",)
    assert places["Bigtown"].population == 0
    said = capsys.readouterr().out                        # what to paste into the pin
    assert hashlib.sha256(out.read_bytes()).hexdigest() in said and f"{out.stat().st_size:_}" in said


def test_only_names_people_use_today_are_kept(source, tmp_path):
    names = built(source(), tmp_path / "places.tsv.gz")["Smalltown"].alternates
    assert set(names) == {"Smallton", "東京", "Pétiteville", "SMT"}


def test_a_town_is_added_when_it_rivals_a_listed_city(source, tmp_path):
    rows = [r for r in source.everything if not r.startswith("30\t")] + [
        geoname("30", "Smalltown", "PPL", population="20000"),
        geoname("70", "Smalltown", "PPL", "US", population="2000"),      # a tenth: a rival
        geoname("71", "Smalltown", "PPL", "GB", population="1999"),      # less: not one
        geoname("72", "Smallton", "PPL", "AU", population="3000"),       # Smalltown's other name
        geoname("73", "Upper Smallton", "PPL", "NZ", population="1000"), # another name for 72, below
        geoname("74", "Nowhere Else", "PPL", "NZ", population="9000"),   # nothing listed is called this
        geoname("75", "Smalltown", "PPLQ", "FR", population="9000")]     # abandoned
    names = [other_name("30", "en", "Smallton"), other_name("72", "en", "Upper Smallton")]
    out = tmp_path / "places.tsv.gz"
    built(source(everything=rows, names=names), out)
    assert {e.geonameid for e in gazetteer.load(out)} == {10, 20, 30, 60, 70, 72, 73}


def test_a_tiny_town_does_not_rival_a_country_or_region(source, tmp_path):
    rows = [geoname("10", "Dominion of Canada", "PCLI", admin1="00", population="41000000")
            if r.startswith("10\t") else r for r in source.everything]
    rows = [geoname("20", "Province of Ontario", "ADM1", population="90000")
            if r.startswith("20\t") else r for r in rows]
    rows += [geoname("70", "Cañada", "PPL", "MX", population="1183"),
             geoname("71", "Ontario", "PPL", "US", population="9000")]    # but this one could be meant
    out = tmp_path / "places.tsv.gz"
    built(source(everything=rows), out)
    places = gazetteer.load(out)
    assert {e.geonameid for e in places} == {10, 20, 30, 60, 71}
    index = locate.Index(places)
    assert locate.locate("canada", "GPE", index)[0] == locate.PLACED


def test_a_town_is_compared_with_the_city_of_its_name_not_the_region(source, tmp_path):
    rows = [geoname("20", "Smalltown Province", "ADM1", population="500000") if r.startswith("20\t")
            else geoname("30", "Smalltown", "PPL", population="20000") if r.startswith("30\t")
            else r for r in source.everything]
    rows.append(geoname("70", "Smalltown", "PPL", "US", population="9000"))
    folder = source(everything=rows)
    (folder / "admin1CodesASCII.txt").write_text("CA.08\tSmalltown\tSmalltown\t20\n")
    out = tmp_path / "places.tsv.gz"
    built(folder, out)
    assert 70 in {e.geonameid for e in gazetteer.load(out)}


def test_an_editor_s_note_is_not_a_place(source, tmp_path, capsys):
    note = "Redford DUPLICATE OF https://www.geonames.org/5006917/redford.html"
    rows = [geoname("30", note, "PPL", population="20000") if r.startswith("30\t") else r
            for r in source.everything]
    assert note not in built(source(everything=rows), tmp_path / "places.tsv.gz")
    assert "left out      1," in capsys.readouterr().out


def test_the_same_files_build_the_same_bytes(source, tmp_path):
    one, two = tmp_path / "one.tsv.gz", tmp_path / "two.tsv.gz"
    built(source(), one)
    built(source(everything=source.everything), two)
    assert one.read_bytes() == two.read_bytes()
    numbers = [e.geonameid for e in gazetteer.load(one)]
    assert numbers == sorted(numbers)


@pytest.mark.parametrize("change", [
    lambda rows: [r for r in rows if not r.startswith("10\t")],
    lambda rows: [geoname("20", "Province of Ontario", "ADM1", lat="") if r.startswith("20\t") else r for r in rows],
], ids=["a country is missing", "a region has no latitude"])
def test_a_country_or_region_without_coordinates_stops_the_build(source, tmp_path, change):
    out = tmp_path / "places.tsv.gz"
    with pytest.raises(SystemExit, match="no coordinates"):
        build_places.main(["--source", str(source(everything=change(source.everything))), "--out", str(out)])
    assert not out.exists()
