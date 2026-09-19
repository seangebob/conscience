"""M2.7: your corrections, applied after automatic resolution.

Automatic matching is deliberately conservative: it merges only what Contacts
proves. Everything it cannot prove — the Apple IDs, a service that looks like a
person — is yours to decide here, with the suggestions from M2.6 as input.

TOML, parsed with the standard library, so the file needs no dependency and
cannot execute anything. It lives beside your data (never in the repo, since it
contains your handles):

    [[merge]]                       # these keys are one person
    keys = ["tel:+16135550123", "mailto:someone@icloud.com"]
    note = "confirmed: she switched phones in 2024"

    [separate]                      # pull keys out of the person they landed in
    keys = ["mailto:shared@example.com"]

    [name]                          # name a person by any of their keys
    "tel:+16135550123" = "Ada Lovelace"

    [kind]                          # person | organization | unknown
    "raw:99999999" = "organization"
"""

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

KINDS = ("person", "organization", "unknown")


class OverridesError(ValueError):
    """The file is malformed. Raised instead of silently ignoring a correction."""


@dataclass
class Overrides:
    merges: list[list[str]] = field(default_factory=list)
    separate: list[str] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=dict)
    kinds: dict[str, str] = field(default_factory=dict)

    @property
    def is_empty(self) -> bool:
        return not (self.merges or self.separate or self.names or self.kinds)

    def keys_mentioned(self) -> set[str]:
        return ({k for group in self.merges for k in group} | set(self.separate)
                | set(self.names) | set(self.kinds))


def load(path: Path | None) -> Overrides:
    """Read an overrides file. A missing file is fine; a broken one is not."""
    if path is None or not Path(path).exists():
        return Overrides()
    try:
        raw = tomllib.loads(Path(path).read_text())
    except tomllib.TOMLDecodeError as error:
        raise OverridesError(f"{path}: {error}") from error
    return parse(raw, source=str(path))


def parse(raw: dict, source: str = "overrides") -> Overrides:
    overrides = Overrides()

    for entry in raw.get("merge", []):
        if not isinstance(entry, dict) or "keys" not in entry:
            raise OverridesError(f"{source}: each [[merge]] needs a `keys` list")
        # In TOML a bare key written under [[merge]] belongs to that entry, so a
        # misplaced `separate = [...]` would vanish silently. Refuse instead.
        unexpected = set(entry) - {"keys", "note"}
        if unexpected:
            raise OverridesError(
                f"{source}: [[merge]] has unexpected field(s) {', '.join(sorted(unexpected))}"
                " — top-level keys must appear above the first [[merge]] block")
        keys = entry["keys"]
        if not isinstance(keys, list) or len(keys) < 2 or not all(isinstance(k, str) for k in keys):
            raise OverridesError(f"{source}: merge keys must be a list of 2+ handle keys")
        overrides.merges.append(list(dict.fromkeys(keys)))

    # Accepted as a top-level list or as [separate] keys = [...]; the section
    # form is safe to put anywhere in the file.
    separate = raw.get("separate", [])
    if isinstance(separate, dict):
        separate = separate.get("keys", [])
    if not isinstance(separate, list) or not all(isinstance(k, str) for k in separate):
        raise OverridesError(f"{source}: `separate` must be a list of handle keys")
    overrides.separate = list(separate)

    for field_name, target in (("name", overrides.names), ("kind", overrides.kinds)):
        section = raw.get(field_name, {})
        if not isinstance(section, dict):
            raise OverridesError(f"{source}: [{field_name}] must be a table of key = value")
        for key, value in section.items():
            if not isinstance(value, str):
                raise OverridesError(f"{source}: [{field_name}] {key} must be a string")
            if field_name == "kind" and value not in KINDS:
                raise OverridesError(
                    f"{source}: kind for {key} must be one of {', '.join(KINDS)}, got {value!r}")
            target[key] = value

    for key in overrides.separate:
        if any(key in group for group in overrides.merges):
            raise OverridesError(f"{source}: {key} is both merged and separated")
    return overrides


TEMPLATE = '''# memgraph overrides — your corrections to automatic handle resolution.
# Keys come from `memgraph suggestions` and `memgraph people`.
# Nothing here is guessed for you: an unconfirmed merge is left unmerged.

# [[merge]]
# keys = ["tel:+15551234567", "mailto:someone@icloud.com"]
# note = "why you believe these are the same person"

# [separate]
# keys = []

# [name]
# "tel:+15551234567" = "Their Name"

# [kind]
# "raw:12345678" = "organization"
'''
