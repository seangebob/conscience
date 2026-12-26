# Downloads the pinned place list. Run once: uv run python scripts/fetch_places.py. Sends nothing
# about you or the places in your messages.

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from conscience.graph import gazetteer  # noqa: E402


def fetch() -> str:
    dest = gazetteer.path()
    if not gazetteer.problems(dest):
        return "already present, verified"
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    part.unlink(missing_ok=True)
    # curl, not urllib: python.org's Python has no certificates until they are installed. The hash
    # is the check that matters.
    subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location",
                    "--retry", "3", "--output", str(part), gazetteer.URL], check=True)
    found = gazetteer.problems(part)
    if found:
        part.unlink()
        raise SystemExit(f"fetch_places: {'; '.join(found)}. Nothing was installed. Try again; if it persists,"
                         " the pin in conscience/graph/gazetteer.py needs looking at.")
    part.chmod(0o444)
    part.replace(dest)
    return f"downloaded {gazetteer.SIZE / 1e6:.1f} MB, verified"


def main() -> int:
    print(f"{gazetteer.NAME}  {fetch()}")
    print(f"\nplace list ready in {gazetteer.PLACES_DIR}\nPlaces: GeoNames (geonames.org), CC BY 4.0.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
