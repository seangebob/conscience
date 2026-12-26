# Which place a name means, where the owner has said: places.toml in the data folder. Not in
# overrides.toml, because a change there makes `resolve` run again, which clears the summaries.

import json
import os
import tomllib
from pathlib import Path

from conscience import db

NONE = "none"          # the owner says it is none of the places offered
HEADER = """\
# conscience: which place each name means, as you chose. The numbers are GeoNames' ids.
# `conscience places --change NAME` changes one. "none" keeps a name off the map.
"""
FIX = "Fix that line, or delete the file and decide again with `conscience places --ambiguous`."


class ChoicesError(ValueError):
    # The file can't be read. Raised, never ignored, and the file is never overwritten.
    pass


def load(path: Path | None = None) -> dict[str, int | None]:
    # {name: geonameid, or None for "none of these"}. No file means no choices yet.
    path = path or db.PLACE_CHOICES
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        raise ChoicesError(f"{path}: {error}. {FIX}") from error
    for name, value in raw.items():
        if value != NONE and (type(value) is not int or value <= 0):
            raise ChoicesError(f"{path}: each line must be a name = a GeoNames id, or \"{NONE}\"."
                               f" {FIX}")
    return {name: None if value == NONE else value for name, value in raw.items()}


def save(name: str, geonameid: int | None, path: Path | None = None) -> None:
    path = path or db.PLACE_CHOICES
    _write({**load(path), name: geonameid}, path)


def forget(name: str, path: Path | None = None) -> None:
    path = path or db.PLACE_CHOICES
    chosen = load(path)
    if name in chosen:
        del chosen[name]
        _write(chosen, path)


def _write(chosen: dict[str, int | None], path: Path) -> None:
    # Beside it and then moved over it, so a crash never leaves half a file. Private to the owner:
    # these are places from their messages.
    # JSON's quoting is TOML's, but for the delete character, which TOML wants escaped too.
    quoted = lambda name: json.dumps(name, ensure_ascii=False).replace("\x7f", "\\u007f")  # noqa: E731
    lines = [f"{quoted(name)} = {json.dumps(NONE if v is None else v)}"
             for name, v in sorted(chosen.items())]
    part = path.with_name(path.name + ".part")
    part.unlink(missing_ok=True)
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with open(fd, "w", encoding="utf-8") as out:
        out.write(HEADER + "\n" + "".join(line + "\n" for line in lines))
    os.replace(part, path)
