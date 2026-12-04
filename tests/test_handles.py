"""M2.1: every handle reduces to a canonical key, or is honestly marked unknown."""

import sqlite3

import pytest

from conscience.db import open_memory
from conscience.resolve.handles import (
    BUSINESS, EMAIL, PHONE, SHORT_CODE, UNKNOWN, USERNAME, dominant_region, format_report,
    normalize, resolve_handles,
)

# libphonenumber rejects the usual 555 fakes, so these are real-format numbers.
E164 = "+16135550123"


@pytest.mark.parametrize("raw, region, key, kind", [
    # Phones, however they were typed. All five formats seen in Contacts appear here.
    (E164, None, f"tel:{E164}", PHONE),
    ("+1 (613) 555-0123", None, f"tel:{E164}", PHONE),
    ("(613) 555-0123", "CA", f"tel:{E164}", PHONE),
    ("(613) 555-0123", "US", f"tel:{E164}", PHONE),          # +1 is shared
    ("6135550123", "CA", f"tel:{E164}", PHONE),
    ("613-555-0123", "CA", f"tel:{E164}", PHONE),
    ("  +1 613 555 0123  ", None, f"tel:{E164}", PHONE),
    ("+63 917 123 4567", None, "tel:+639171234567", PHONE),  # international keeps its country
    ("+44 20 7946 0958", None, "tel:+442079460958", PHONE),
    # Email / Apple ID
    ("Someone@Example.COM", None, "mailto:someone@example.com", EMAIL),
    ("mailto:Someone@Example.COM", None, "mailto:someone@example.com", EMAIL),
    (f"tel:{E164}", None, f"tel:{E164}", PHONE),
    ("discord:User-123", None, "user:discord:user-123", USERNAME),
    ("  a.b+tag@example.co.uk ", None, "mailto:a.b+tag@example.co.uk", EMAIL),
    # Services, not people
    ("262966", None, "shortcode:262966", SHORT_CODE),
    ("12345", "CA", "shortcode:12345", SHORT_CODE),
    ("urn:biz:8a2b1c3d-0000-4444-9999-abcdef012345", None,
     "biz:urn:biz:8a2b1c3d-0000-4444-9999-abcdef012345", BUSINESS),
    ("VERIFY", None, "biz:verify", BUSINESS),
    ("MyBank", None, "biz:mybank", BUSINESS),
    # Not classifiable: kept verbatim rather than guessed at
    ("99999999", "CA", "raw:99999999", UNKNOWN),
    ("not an email@", None, "raw:not an email@", UNKNOWN),
    ("foo@bar", None, "raw:foo@bar", UNKNOWN),
    ("", None, "raw:", UNKNOWN),
    (None, None, "raw:", UNKNOWN),
])
def test_normalize(raw, region, key, kind):
    identity = normalize(raw, region)
    assert (identity.key, identity.kind) == (key, kind)
    assert identity.key.endswith(identity.value) or identity.value == ""


def test_local_number_needs_a_region():
    """Without a region a local-form number is ambiguous, so it must not become a person."""
    assert normalize("(613) 555-0123", None).kind == UNKNOWN
    assert normalize("(613) 555-0123", "CA").kind == PHONE


def test_person_kinds():
    assert normalize(E164, None).is_person and normalize("a@b.co", None).is_person
    assert normalize("discord:123", None).is_person
    assert not normalize("262966", None).is_person
    assert not normalize("VERIFY", None).is_person
    assert not normalize("99999999", "CA").is_person


@pytest.mark.parametrize("raw", [E164, "a@b.co", "262966", "VERIFY", "99999999"])
def test_normalizing_a_key_value_again_is_stable(raw):
    once = normalize(raw, "CA")
    assert normalize(once.value, "CA").key == once.key


# --- against the handles table -------------------------------------------------

@pytest.fixture
def mem(tmp_path):
    conn = open_memory(tmp_path / "memory.db")
    conn.executescript("""
        CREATE TABLE handles (id INTEGER PRIMARY KEY, source TEXT, raw TEXT, region TEXT,
                              transport TEXT, UNIQUE (source, raw));
        CREATE TABLE messages (id INTEGER PRIMARY KEY, source TEXT, sender TEXT, counterpart TEXT,
                               is_from_me INTEGER DEFAULT 0);
    """)
    return conn


def add(conn, raw, region="CA", source="imessage_mac"):
    conn.execute("INSERT INTO handles (source, raw, region) VALUES (?, ?, ?)", (source, raw, region))


def keys(conn):
    return {r[0]: r[1] for r in conn.execute(
        "SELECT h.raw, k.key FROM handles h JOIN handle_keys k ON k.handle_id = h.id")}


def test_resolve_classifies_every_handle(mem):
    for raw in [E164, "(613) 555-0123", "a@b.co", "262966", "VERIFY", "99999999"]:
        add(mem, raw)
    report = resolve_handles(mem)
    assert report["classified"] == report["handles"] == 6
    assert report["by_kind"] == {PHONE: 2, EMAIL: 1, SHORT_CODE: 1, BUSINESS: 1, UNKNOWN: 1}
    assert report["person_keys"] == 2       # the two phones share one key, plus the email
    assert "unclassified" in format_report(report)


def test_differently_written_numbers_share_one_key(mem):
    add(mem, E164)
    add(mem, "(613) 555-0123")
    add(mem, "613-555-0123")
    report = resolve_handles(mem)
    assert len(set(keys(mem).values())) == 1
    assert report["keys_shared_by_multiple_handles"] == 1


def test_handles_without_region_use_the_dominant_one(mem):
    for _ in range(3):
        pass
    add(mem, E164, region="CA")
    add(mem, "+16135550124", region="CA")
    add(mem, "(613) 555-0125", region=None)     # no hint of its own
    assert dominant_region(mem) == "CA"
    resolve_handles(mem)
    assert keys(mem)["(613) 555-0125"] == "tel:+16135550125"


def test_explicit_region_overrides_the_default(mem):
    add(mem, "(020) 7946 0958", region=None)
    resolve_handles(mem, default_region="GB")
    assert keys(mem)["(020) 7946 0958"] == "tel:+442079460958"


def test_same_handle_from_two_sources_gets_the_same_key(mem):
    add(mem, E164, source="imessage_mac")
    add(mem, E164, source="whatsapp_export")
    report = resolve_handles(mem)
    assert len(set(keys(mem).values())) == 1
    assert report["keys_shared_by_multiple_handles"] == 1


def test_unknown_handles_are_reported_with_their_traffic(mem):
    add(mem, "99999999")
    mem.execute("INSERT INTO messages (source, sender, is_from_me) VALUES"
                " ('imessage_mac', '99999999', 0), ('imessage_mac', '99999999', 0)")
    report = resolve_handles(mem)
    assert report["unknown_handles"] == 1
    assert report["unknown_handle_messages"] == 2
    assert report["unknown_handle_messages_sent_by_me"] == 0


def test_rerun_rebuilds_without_duplicates(mem):
    add(mem, E164)
    resolve_handles(mem)
    resolve_handles(mem)
    assert mem.execute("SELECT count(*) FROM handle_keys").fetchone()[0] == 1


def test_failure_leaves_previous_keys_intact(mem, monkeypatch):
    add(mem, E164)
    resolve_handles(mem)
    before = keys(mem)

    def boom(*args, **kwargs):
        raise RuntimeError("normalizer blew up")

    monkeypatch.setattr("conscience.resolve.handles.normalize", boom)
    with pytest.raises(RuntimeError):
        resolve_handles(mem)
    assert keys(mem) == before, "a failed run must not wipe the previous keys"


def test_missing_regions_use_the_same_sources_dominant_region(mem):
    add(mem, "+16135550123", region="CA", source="imessage_mac")
    add(mem, "+442079460958", region="GB", source="whatsapp_export")
    add(mem, "(020) 7946 0958", region=None, source="whatsapp_export")

    resolve_handles(mem)

    row = mem.execute(
        "SELECT k.key FROM handle_keys k JOIN handles h ON h.id = k.handle_id"
        " WHERE h.source = 'whatsapp_export' AND h.raw = '(020) 7946 0958'"
    ).fetchone()
    assert row[0] == "tel:+442079460958"


def test_source_without_any_region_does_not_borrow_another_sources_region(mem):
    add(mem, "+16135550123", region="CA", source="imessage_mac")
    add(mem, "(020) 7946 0958", region=None, source="signal_export")

    resolve_handles(mem)

    row = mem.execute(
        "SELECT k.kind FROM handle_keys k JOIN handles h ON h.id = k.handle_id"
        " WHERE h.source = 'signal_export'"
    ).fetchone()
    assert row[0] == UNKNOWN
