"""M2.3/M2.4/M2.5: handles become people, services stay out, the owner is one person."""

import pytest

from memgraph.db import open_memory
from memgraph.resolve.contacts import load_contacts
from memgraph.resolve.handles import resolve_handles
from memgraph.resolve.overrides import Overrides, OverridesError
from memgraph.resolve.people import build_people, format_report
from tests.fixtures.contactsdb import ContactsDB

ADA, BOB = "+16135550123", "+16135550124"


@pytest.fixture
def mem(tmp_path):
    """memory.db with M1's tables, ready for handles to be added."""
    conn = open_memory(tmp_path / "memory.db")
    conn.executescript("""
        CREATE TABLE handles (id INTEGER PRIMARY KEY, source TEXT, raw TEXT, region TEXT,
            transport TEXT, is_self INTEGER NOT NULL DEFAULT 0, UNIQUE (source, raw));
        CREATE TABLE messages (id INTEGER PRIMARY KEY, source TEXT NOT NULL, sender TEXT,
            counterpart TEXT, chat_kind TEXT DEFAULT 'direct', is_from_me INTEGER DEFAULT 0,
            ts_unix INTEGER DEFAULT 0);
    """)
    return conn


def add_handle(conn, raw, *, region="CA", is_self=0, source="imessage_mac"):
    conn.execute("INSERT INTO handles (source, raw, region, is_self) VALUES (?, ?, ?, ?)",
                 (source, raw, region, is_self))


def add_message(conn, *, sender=None, counterpart=None, chat_kind="direct", from_me=0,
                source="imessage_mac"):
    conn.execute("INSERT INTO messages (source, sender, counterpart, chat_kind, is_from_me)"
                 " VALUES (?, ?, ?, ?, ?)", (source, sender, counterpart, chat_kind, from_me))


def people(conn):
    return {r[0]: dict(name=r[1], kind=r[2], is_self=r[3]) for r in conn.execute(
        "SELECT p.id, p.name, p.kind, p.is_self FROM persons p")}


def person_of(conn, key):
    row = conn.execute("SELECT person_id FROM person_handles WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def resolve_all(conn, contacts_paths=(), region="CA"):
    resolve_handles(conn, default_region=region)
    load_contacts(conn, list(contacts_paths), region=region)
    return build_people(conn)


def test_unmatched_handles_become_anonymous_people(mem):
    add_handle(mem, ADA)
    add_handle(mem, BOB)
    report = resolve_all(mem)
    assert (report["people"], report["named"], report["anonymous"]) == (2, 0, 2)
    assert person_of(mem, f"tel:{ADA}") != person_of(mem, f"tel:{BOB}")


def test_contact_gives_a_name_and_joins_its_handles(mem, tmp_path):
    book = ContactsDB(tmp_path / "a.abcddb")
    pk = book.contact("uid-1", first="Ada", last="Lovelace")
    book.phone(pk, "(613) 555-0123")
    book.email(pk, "ada@example.com")

    add_handle(mem, ADA)                  # texts from her phone
    add_handle(mem, "ada@example.com")    # and her Apple ID
    report = resolve_all(mem, [book.done()])

    assert person_of(mem, f"tel:{ADA}") == person_of(mem, "mailto:ada@example.com")
    assert report["people"] == 1 and report["named"] == 1
    assert report["multi_handle_people"] == 1


def test_handles_are_not_merged_without_contact_evidence(mem):
    """Two handles of the same human stay separate until M2.6/M2.7 say otherwise."""
    add_handle(mem, ADA)
    add_handle(mem, "ada@example.com")
    report = resolve_all(mem)
    assert report["people"] == 2
    assert person_of(mem, f"tel:{ADA}") != person_of(mem, "mailto:ada@example.com")


@pytest.mark.parametrize("raw, kind", [
    ("262966", "organization"),      # short code
    ("VERIFY", "organization"),      # alphabetic SMS sender
    ("urn:biz:abc-123", "organization"),
    ("99999999", "unknown"),         # 8 digits: neither dialable nor a short code
    (ADA, "person"),
    ("ada@example.com", "person"),
    ("discord:ada-123", "person"),
])
def test_kind_classification(mem, raw, kind):
    add_handle(mem, raw)
    resolve_all(mem)
    assert list(people(mem).values())[0]["kind"] == kind


def test_organizations_are_excluded_from_people(mem):
    add_handle(mem, ADA)
    add_handle(mem, "262966")
    add_handle(mem, "VERIFY")
    report = resolve_all(mem)
    assert (report["people"], report["organizations"]) == (1, 2)


def test_owner_handles_collapse_into_one_self_person(mem):
    for raw in (ADA, "me@example.com", "+16135550999"):
        add_handle(mem, raw, is_self=1)
    add_handle(mem, BOB)
    report = resolve_all(mem)
    selves = [p for p in people(mem).values() if p["is_self"]]
    assert len(selves) == 1, "every handle you send from is one person: you"
    assert report["self_handles"] == 3
    assert report["multi_handle_people"] == 0
    assert report["people"] == 1, "you are not counted among the people you talk to"


def test_self_is_named_from_your_own_contact_card(mem, tmp_path):
    book = ContactsDB(tmp_path / "a.abcddb")
    pk = book.contact("uid-me", first="Me", last="Myself")
    book.phone(pk, ADA)
    add_handle(mem, ADA, is_self=1)
    resolve_all(mem, [book.done()])
    me = [p for p in people(mem).values() if p["is_self"]][0]
    assert me["name"] == "Me Myself"


def test_every_key_belongs_to_exactly_one_person(mem, tmp_path):
    book = ContactsDB(tmp_path / "a.abcddb")
    pk = book.contact("uid-1", first="Ada")
    book.phone(pk, ADA)
    book.email(pk, "ada@example.com")
    for raw in (ADA, "ada@example.com", BOB, "262966"):
        add_handle(mem, raw)
    resolve_all(mem, [book.done()])
    total, distinct = mem.execute(
        "SELECT count(*), count(DISTINCT key) FROM person_handles").fetchone()
    assert total == distinct == 4


def test_contact_handles_never_seen_in_messages_still_belong_to_the_person(mem, tmp_path):
    book = ContactsDB(tmp_path / "a.abcddb")
    pk = book.contact("uid-1", first="Ada")
    book.phone(pk, ADA)
    book.phone(pk, "+16135550777")     # a number she never texted from
    add_handle(mem, ADA)
    resolve_all(mem, [book.done()])
    assert person_of(mem, "tel:+16135550777") == person_of(mem, f"tel:{ADA}")


def test_person_messages_view_attributes_direct_and_group_messages(mem):
    add_handle(mem, ADA)
    add_handle(mem, BOB)
    add_message(mem, sender=ADA, counterpart=ADA)                       # received, direct
    add_message(mem, counterpart=ADA, from_me=1)                        # sent, direct
    add_message(mem, sender=BOB, chat_kind="group")                     # group, from Bob
    add_message(mem, chat_kind="group", from_me=1)                      # yours to a group
    report = resolve_all(mem)

    counts = {r[0]: r[1] for r in mem.execute(
        "SELECT ph.key, count(*) FROM person_messages pm"
        " JOIN person_handles ph ON ph.person_id = pm.person_id GROUP BY 1")}
    assert counts == {f"tel:{ADA}": 2, f"tel:{BOB}": 1}
    assert report["messages_attributable"] == 3, "your own group messages name nobody"
    assert report["messages_resolved"] == 3


def test_report_reads_sensibly(mem):
    add_handle(mem, ADA)
    add_handle(mem, "262966")
    text = format_report(resolve_all(mem))
    assert "people" in text and "organizations" in text


def test_rerun_rebuilds_without_duplicates(mem):
    add_handle(mem, ADA)
    resolve_all(mem)
    report = resolve_all(mem)
    assert report["people"] == 1
    assert mem.execute("SELECT count(*) FROM persons").fetchone()[0] == 1


def test_failure_leaves_previous_people_intact(mem, monkeypatch):
    add_handle(mem, ADA)
    resolve_all(mem)
    before = people(mem)
    monkeypatch.setattr("memgraph.resolve.people._kind_for",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        build_people(mem)
    assert people(mem) == before


def test_self_status_propagates_to_every_handle_on_contact(mem, tmp_path):
    book = ContactsDB(tmp_path / "self.abcddb")
    pk = book.contact("uid-me", first="Me")
    book.phone(pk, ADA)
    book.email(pk, "me@example.com")
    add_handle(mem, ADA, is_self=1)

    report = resolve_all(mem, [book.done()])

    self_rows = mem.execute(
        "SELECT ph.key FROM person_handles ph JOIN persons p ON p.id = ph.person_id"
        " WHERE p.is_self = 1 ORDER BY ph.key"
    ).fetchall()
    assert [r[0] for r in self_rows] == ["mailto:me@example.com", f"tel:{ADA}"]
    assert report["people"] == 0


@pytest.mark.parametrize("merge", [
    [f"tel:{ADA}", f"tel:{BOB}"],
    [f"tel:{BOB}", f"tel:{ADA}"],
])
def test_merge_between_self_and_another_person_is_rejected(mem, merge):
    add_handle(mem, ADA, is_self=1)
    add_handle(mem, BOB)
    resolve_all(mem)

    with pytest.raises(OverridesError, match="cannot merge.*own handles"):
        build_people(mem, Overrides(merges=[merge]))

    assert mem.execute("SELECT count(*) FROM persons").fetchone()[0] == 2
    assert mem.execute("SELECT count(*) FROM persons WHERE is_self = 1").fetchone()[0] == 1


def test_separating_a_self_handle_is_rejected(mem):
    add_handle(mem, ADA, is_self=1)
    add_handle(mem, BOB, is_self=1)
    resolve_all(mem)

    with pytest.raises(OverridesError, match="cannot separate your own handle"):
        build_people(mem, Overrides(separate=[f"tel:{BOB}"]))

    assert mem.execute("SELECT count(*) FROM persons").fetchone()[0] == 1
    assert mem.execute("SELECT count(*) FROM persons WHERE is_self = 1").fetchone()[0] == 1


def test_shared_contact_key_is_reported_and_not_assigned_by_row_order(mem, tmp_path):
    book = ContactsDB(tmp_path / "shared.abcddb")
    first = book.contact("uid-1", first="Ada")
    second = book.contact("uid-2", first="Bob")
    book.phone(first, ADA)
    book.phone(second, ADA)
    add_handle(mem, ADA)

    report = resolve_all(mem, [book.done()])

    row = mem.execute(
        "SELECT p.name, p.contact_id FROM persons p JOIN person_handles ph"
        " ON ph.person_id = p.id WHERE ph.key = ?", (f"tel:{ADA}",)
    ).fetchone()
    assert tuple(row) == (None, None)
    assert report["shared_contact_keys"] == 1
    assert "shared Contact keys" in format_report(report)


def test_organization_contact_with_phone_stays_out_of_people(mem, tmp_path):
    book = ContactsDB(tmp_path / "organization.abcddb")
    pk = book.contact("uid-org", organization="Example Company")
    book.phone(pk, ADA)
    add_handle(mem, ADA)

    report = resolve_all(mem, [book.done()])

    row = mem.execute(
        "SELECT p.name, p.kind FROM persons p JOIN person_handles ph"
        " ON ph.person_id = p.id WHERE ph.key = ?", (f"tel:{ADA}",)
    ).fetchone()
    assert tuple(row) == ("Example Company", "organization")
    assert report["people"] == 0
    assert report["organizations"] == 1


def test_messages_with_self_are_not_reported_as_messages_with_people(mem):
    add_handle(mem, ADA, is_self=1)
    add_message(mem, counterpart=ADA, from_me=1)

    report = resolve_all(mem)

    assert report["people"] == 0
    assert report["messages_resolved"] == 1
    assert report["messages_with_people"] == 0
