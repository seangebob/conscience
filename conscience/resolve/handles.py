"""M2.1: normalize and classify every handle.

One person reaches you as `+15551234567`, `(555) 123-4567` and an Apple ID
email. Matching only works once every handle is reduced to a canonical key, so
this runs before anything else in M2.

Keys are scheme-prefixed so that different kinds can never collide and the kind
is readable from the key alone:

    tel:+15551234567      a real phone number, E.164
    mailto:a@example.com  an email address / Apple ID
    user:discord:12345    a service-qualified human username
    shortcode:262966      a 2FA or marketing sender, not a person
    biz:urn:biz:...       Apple Business Chat, or an alphabetic SMS sender
    raw:whatever          unclassifiable; kept verbatim so nothing is lost

Phone numbers written in local form are ambiguous without a country, so each
handle carries the region its source recorded (`CA` throughout this data).
"""

import re
import sqlite3
from collections import Counter
from dataclasses import dataclass

from conscience.resolve import drop_downstream
import phonenumbers

PHONE, EMAIL, USERNAME, SHORT_CODE, BUSINESS, UNKNOWN = (
    "phone", "email", "username", "short_code", "business", "unknown"
)
KINDS = (PHONE, EMAIL, USERNAME, SHORT_CODE, BUSINESS, UNKNOWN)
PERSON_KINDS = (PHONE, EMAIL, USERNAME)  # kinds that can belong to a human

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_SHORT_CODE = re.compile(r"^[0-9]{1,6}$")
_ALPHA_SENDER = re.compile(r"^[A-Za-z][A-Za-z0-9 ._-]{0,31}$")
_SCHEME_HANDLE = re.compile(r"^([a-z][a-z0-9+.-]*):(.+)$", re.IGNORECASE)

SCHEMA = [
    """CREATE TABLE handle_keys (
        handle_id INTEGER PRIMARY KEY REFERENCES handles(id),
        key       TEXT NOT NULL,
        kind      TEXT NOT NULL CHECK (kind IN
                  ('phone', 'email', 'username', 'short_code', 'business', 'unknown')),
        value     TEXT NOT NULL      -- the key without its scheme prefix
    )""",
    "CREATE INDEX handle_keys_key ON handle_keys (key)",
]


@dataclass(frozen=True)
class Identity:
    key: str
    kind: str
    value: str

    @property
    def is_person(self) -> bool:
        return self.kind in PERSON_KINDS


def normalize(raw: str | None, region: str | None = None) -> Identity:
    """Reduce one handle to a canonical key. Never raises, never loses a handle."""
    text = (raw or "").strip()
    if not text:
        return Identity("raw:", UNKNOWN, "")
    lowered = text.lower()

    if lowered.startswith("mailto:"):
        identity = normalize(text[len("mailto:"):], region)
        return identity if identity.kind == EMAIL else Identity(f"raw:{lowered}", UNKNOWN, lowered)
    if lowered.startswith("tel:"):
        identity = normalize(text[len("tel:"):], region)
        return identity if identity.kind == PHONE else Identity(f"raw:{lowered}", UNKNOWN, lowered)

    # Apple Business Chat and explicit derived key schemes.
    if lowered.startswith("urn:"):
        return Identity(f"biz:{lowered}", BUSINESS, lowered)
    if lowered.startswith("biz:"):
        value = lowered[len("biz:"):]
        return Identity(f"biz:{value}", BUSINESS, value)
    if lowered.startswith("shortcode:"):
        value = lowered[len("shortcode:"):]
        return (Identity(f"shortcode:{value}", SHORT_CODE, value)
                if _SHORT_CODE.fullmatch(value)
                else Identity(f"raw:{lowered}", UNKNOWN, lowered))
    if lowered.startswith("raw:"):
        return Identity(lowered, UNKNOWN, lowered[len("raw:"):])

    scheme = _SCHEME_HANDLE.fullmatch(text)
    if scheme:
        value = f"{scheme.group(1).lower()}:{scheme.group(2).strip().lower()}"
        return Identity(f"user:{value}", USERNAME, value)

    if "@" in text:
        if _EMAIL.match(lowered):
            return Identity(f"mailto:{lowered}", EMAIL, lowered)
        return Identity(f"raw:{lowered}", UNKNOWN, lowered)

    # 2FA / marketing senders: short, digits only, never internationally dialable.
    if _SHORT_CODE.match(text):
        return Identity(f"shortcode:{text}", SHORT_CODE, text)

    try:
        parsed = phonenumbers.parse(text, region)
    except phonenumbers.NumberParseException:
        parsed = None
    if parsed is not None and phonenumbers.is_valid_number(parsed):
        e164 = phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
        return Identity(f"tel:{e164}", PHONE, e164)

    # Alphabetic SMS sender ids ("VERIFY", "MyBank") are businesses, not people.
    if _ALPHA_SENDER.match(text):
        return Identity(f"biz:{lowered}", BUSINESS, lowered)

    return Identity(f"raw:{lowered}", UNKNOWN, lowered)


def dominant_region(conn: sqlite3.Connection) -> str | None:
    """The overall dominant region, used for Contacts and display."""
    row = conn.execute(
        "SELECT region FROM handles WHERE region IS NOT NULL AND region != ''"
        " GROUP BY region ORDER BY count(*) DESC, region LIMIT 1").fetchone()
    return row[0] if row else None


def dominant_regions(conn: sqlite3.Connection) -> dict[str, str]:
    """Most common non-empty region per source, with deterministic tie-breaking."""
    rows = conn.execute(
        "SELECT source, region, count(*) AS n FROM handles"
        " WHERE region IS NOT NULL AND region != ''"
        " GROUP BY source, region ORDER BY source, n DESC, region"
    )
    result: dict[str, str] = {}
    for source, region, _ in rows:
        result.setdefault(source, region)
    return result


def resolve_handles(conn: sqlite3.Connection, default_region: str | None = None, *,
                    manage_transaction: bool = True) -> dict:
    """Rebuild handle_keys from handles. Safe to re-run; no re-ingest needed."""
    fallback = default_region or dominant_region(conn)
    source_fallbacks = dominant_regions(conn)
    if manage_transaction:
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
    try:
        drop_downstream(conn, "handles")
        for stmt in SCHEMA:
            conn.execute(stmt)
        counts: Counter = Counter()
        rows = []
        for handle_id, source, raw, region in conn.execute(
                "SELECT id, source, raw, region FROM handles ORDER BY id"):
            region_hint = region or default_region or source_fallbacks.get(source)
            identity = normalize(raw, region_hint)
            counts[identity.kind] += 1
            rows.append((handle_id, identity.key, identity.kind, identity.value))
        conn.executemany(
            "INSERT INTO handle_keys (handle_id, key, kind, value) VALUES (?, ?, ?, ?)", rows)
        report = _report(conn, counts, fallback)
        report["regions_by_source"] = source_fallbacks
        if manage_transaction:
            conn.execute("COMMIT")
    except BaseException:
        if manage_transaction:
            conn.execute("ROLLBACK")
        raise
    return report


def _report(conn: sqlite3.Connection, counts: Counter, region: str | None) -> dict:
    q = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "region_used": region,
        "handles": q("SELECT count(*) FROM handles"),
        "classified": q("SELECT count(*) FROM handle_keys"),
        "by_kind": {kind: counts.get(kind, 0) for kind in KINDS if counts.get(kind)},
        "distinct_keys": q("SELECT count(DISTINCT key) FROM handle_keys"),
        "person_keys": q("SELECT count(DISTINCT key) FROM handle_keys"
                         " WHERE kind IN ('phone', 'email', 'username')"),
        "keys_shared_by_multiple_handles": q(
            "SELECT count(*) FROM (SELECT key FROM handle_keys GROUP BY key HAVING count(*) > 1)"),
        # Unknown handles are judgement calls, deferred to overrides (M2.7)
        # rather than guessed: calling a person a service silently drops them.
        "unknown_handles": counts.get(UNKNOWN, 0),
        "unknown_handle_messages": q(
            "SELECT count(*) FROM messages m JOIN handles h"
            "   ON h.source = m.source AND h.raw = coalesce(m.sender, m.counterpart)"
            " JOIN handle_keys k ON k.handle_id = h.id WHERE k.kind = 'unknown'"),
        "unknown_handle_messages_sent_by_me": q(
            "SELECT count(*) FROM messages m JOIN handles h"
            "   ON h.source = m.source AND h.raw = coalesce(m.sender, m.counterpart)"
            " JOIN handle_keys k ON k.handle_id = h.id"
            " WHERE k.kind = 'unknown' AND m.is_from_me = 1"),
    }


def format_report(report: dict) -> str:
    kinds = "".join(f"\n  {kind:<12} {n:>6,}" for kind, n in report["by_kind"].items())
    return (
        f"region for local numbers   {report['region_used'] or 'unset'}\n"
        f"handles classified         {report['classified']:>6,} of {report['handles']:,}{kinds}\n"
        f"distinct keys              {report['distinct_keys']:>6,}"
        f"   (people: {report['person_keys']:,})\n"
        f"handles merged by key      {report['keys_shared_by_multiple_handles']:>6,}\n"
        + (f"unclassified               {report['unknown_handles']:>6,}"
           f"   ({report['unknown_handle_messages']:,} messages,"
           f" {report['unknown_handle_messages_sent_by_me']:,} sent by you)"
           "\n  -> decide these in overrides.toml (M2.7); they are excluded from people"
           if report["unknown_handles"] else "unclassified                    0")
    )
