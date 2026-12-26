# Cuts GeoNames' public files down to the place list conscience uses. Only for making a new release
# of that list: everyone else runs scripts/fetch_places.py.

import argparse
import gzip
import hashlib
import subprocess
import sys
import zipfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from conscience.graph.gazetteer import COLUMNS  # noqa: E402
from conscience.graph.locate import key  # noqa: E402

DUMP = "https://download.geonames.org/export/dump"
SOURCES = ("cities15000.zip", "countryInfo.txt", "admin1CodesASCII.txt", "allCountries.zip",
           "alternateNamesV2.zip")
# Countries that no longer exist but are still in countryInfo.txt.
DISSOLVED = {"AN", "CS"}
# Places nobody lives in any more.
ABANDONED = {"PPLH", "PPLQ", "PPLW", "PPLCH"}
# "Languages" of alternateNamesV2 that are not names people use: links, codes and postcodes.
NOT_NAMES = {"link", "wkdt", "post", "iata", "icao", "faac", "tcid", "unlc", "phon", "piny", "fr_1793"}
# Shorter ones in plain letters are codes ("ON", "IN") that are also everyday words.
MIN_ALTERNATE = 3
# A town too small for the list is added if every listed place that goes by its name is at most this
# many times larger. Without it, a listed city could look like the only place the name can mean.
RIVAL = 10
MIN_RIVAL = 1_000               # people


def fetch(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name in SOURCES:
        if not (folder / name).exists():
            print(f"downloading {name}", flush=True)
            part = folder / f"{name}.part"
            subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location", "--retry", "3",
                            "--output", str(part), f"{DUMP}/{name}"], check=True)
            part.replace(folder / name)


def _lines(folder: Path, archive: str):
    # The rows of the file inside `archive`, as bytes: decoding only the few kept is much faster.
    member = archive.replace(".zip", ".txt")
    with zipfile.ZipFile(folder / archive) as z, z.open(member) as lines:
        yield from lines


def wanted(folder: Path) -> tuple[dict[bytes, str], dict[bytes, str]]:
    # {geonameid: kind} for every country, region and city to keep, and {geonameid: everyday name}
    # for countries and regions: the full dump has "Republic of Singapore".
    kinds = {line.split(b"\t", 1)[0]: "city" for line in _lines(folder, "cities15000.zip")}
    everyday = {}
    for line in (folder / "admin1CodesASCII.txt").read_bytes().splitlines():
        fields = line.split(b"\t")
        kinds[fields[3]], everyday[fields[3]] = "region", fields[1].decode()
    for line in (folder / "countryInfo.txt").read_bytes().splitlines():
        if not line.startswith(b"#"):
            fields = line.split(b"\t")
            if fields[0].decode() not in DISSOLVED:
                # Last, so a place that is on two lists is a country.
                kinds[fields[16]], everyday[fields[16]] = "country", fields[4].decode()
    return kinds, everyday


def _is_note(name: str) -> bool:
    # An editor's note left as a name: "Redford DUPLICATE OF https://www.geonames.org/…".
    return "://" in name or "www." in name


def places(folder: Path, kinds: dict[bytes, str], everyday: dict[bytes, str]
           ) -> tuple[dict[bytes, list[str]], dict[bytes, str], dict[bytes, list[str]]]:
    # {geonameid: its columns, without alternates}, {geonameid: its name in the dump}, and the same
    # columns for the towns left out. From the full dump: the lists of countries and regions have no
    # coordinates.
    out, formal, skipped, small, notes = {}, {}, set(), {}, 0
    for line in _lines(folder, "allCountries.zip"):
        number = line[:line.index(b"\t")]
        if number not in kinds:
            # Most of the dump's 13 million rows end here: decode only towns of 1,000 or more.
            if b"\tP\tPPL" in line and len(line.split(b"\t", 15)[14]) >= len(str(MIN_RIVAL)):
                f = line.decode().split("\t")
                notes += _is_note(f[1])
                if f[7] not in ABANDONED and not _is_note(f[1]):
                    small[number] = [f[0], "city", f[1], f[4], f[5], f[8], f[10], f[14]]
            continue
        f = line.decode().rstrip("\n").split("\t")
        if kinds[number] == "city" and (f[7] in ABANDONED or _is_note(f[1])):
            notes += _is_note(f[1])
            skipped.add(number)
            continue
        formal[number] = f[1]
        out[number] = [f[0], kinds[number], everyday.get(number) or f[1], f[4], f[5], f[8], f[10], f[14] or "0"]
    missing = kinds.keys() - out.keys() - skipped
    bad = [n for n, row in out.items() if not row[3] or not row[4]]
    if missing or bad:
        raise SystemExit(f"build_places: no coordinates for {_say(missing | set(bad), kinds)}."
                         " Nothing was written.")
    print(f"left out      {notes:,}, with an editor's note for a name")
    return out, formal, small


def rivals(small: dict[bytes, list[str]], rows: dict[bytes, list[str]],
           names: dict[bytes, list[str]]) -> dict[bytes, list[str]]:
    # The towns to add because the listed place that goes by their name is of comparable size. As in
    # locate.py, other names count only if no place has the name as its own.
    keys = {number: key(row[2]) for number, row in small.items()}
    # The largest place with each name: cities by own name, any place by own name, then the same by
    # other names. The first that has the name decides, so a town is compared with the city of that
    # name, not its region, but Cañada, a town of 1,183, is compared with Canada.
    largest: list[dict[str, int]] = [{}, {}, {}, {}]

    def count(number: bytes, row: list[str]) -> None:
        for first, each in ((0, [row[2]]), (2, names.get(number, ()))):
            for sizes in largest[first if row[1] == "city" else first + 1:first + 2]:
                for k in map(key, each):
                    sizes[k] = max(sizes.get(k, 0), int(row[7]))

    def compared_with(k: str) -> int | None:
        return next((sizes[k] for sizes in largest if k in sizes), None)

    for number, row in rows.items():
        count(number, row)
    out: dict[bytes, list[str]] = {}
    while True:                     # an added town brings names of its own, which can have rivals
        new = {}
        for number, k in keys.items():
            size = None if number in out else compared_with(k)
            if size is not None and int(small[number][7]) * RIVAL >= size:
                new[number] = small[number]
        if not new:
            return out
        out |= new
        for number, row in new.items():
            count(number, row)


def _say(numbers, kinds) -> str:
    each = Counter(kinds[n] for n in numbers)
    some = ", ".join(sorted(n.decode() for n in numbers)[:10])
    return ", ".join(f"{n} of kind {kind}" for kind, n in sorted(each.items())) + f" (geonameid {some})"


def alternates(folder: Path, rows: dict[bytes, list[str]],
               formal: dict[bytes, str]) -> dict[bytes, list[str]]:
    # {geonameid: other names in use today}.
    out: dict[bytes, set[str]] = {n: {name} for n, name in formal.items() if name != rows[n][2]}
    for line in _lines(folder, "alternateNamesV2.zip"):
        number = line.split(b"\t", 2)[1]
        if number not in rows:
            continue
        f = line.decode().rstrip("\r\n").split("\t")
        f += [""] * (10 - len(f))
        language, name, historic, until = f[2], " ".join(f[3].split()), f[7], f[9]
        if language in NOT_NAMES or historic == "1" or until or "|" in name:
            continue
        if name.isascii() and len(name.strip(". ")) < MIN_ALTERNATE or name == rows[number][2]:
            continue
        out.setdefault(number, set()).add(name)
    return {number: sorted(names) for number, names in out.items()}


def write(rows: dict[bytes, list[str]], names: dict[bytes, list[str]], out: Path) -> tuple[int, str]:
    # The same input gives the same bytes: sorted, with no time or file name in the gzip header.
    lines = ["\t".join(COLUMNS)]
    for number in sorted(rows, key=int):
        lines.append("\t".join([*rows[number], "|".join(names.get(number, ()))]))
    data = gzip.compress(("\n".join(lines) + "\n").encode(), 9, mtime=0)
    out.write_bytes(data)
    return len(data), hashlib.sha256(data).hexdigest()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Make a new place list from GeoNames' public files.")
    parser.add_argument("--source", type=Path, required=True,
                        help="folder for GeoNames' files; any that are missing are downloaded (630 MB)")
    parser.add_argument("--out", type=Path, required=True, help="the list to write, ending in .tsv.gz")
    args = parser.parse_args(argv)
    fetch(args.source)
    rows, formal, small = places(args.source, *wanted(args.source))
    names = alternates(args.source, rows | small, formal)
    added = rivals(small, rows, names)
    rows |= added
    size, sha = write(rows, names, args.out)
    for kind, n in sorted(Counter(row[1] for row in rows.values()).items()):
        print(f"{kind:<10}{n:>8,}")
    print(f"small towns   {len(added):,}, among the cities")
    print(f"other names   {sum(len(names.get(number, ())) for number in rows):,}")
    print(f"\nwrote {args.out}\nFor conscience/graph/gazetteer.py:\n"
          f'NAME = "{args.out.name}"\nSIZE = {size:_}\nSHA256 = "{sha}"')
    return 0


if __name__ == "__main__":
    sys.exit(main())
