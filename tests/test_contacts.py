"""M2.2: reading Contacts, with the same normalization messages get."""

import sqlite3

import pytest

from conscience.db import open_memory
from conscience.resolve.contacts import contact_db_paths, format_report, load_contacts, read_db
from conscience.demo.contactsdb import CONTACT_ENT, GROUP_ENT, ContactsDB

E164 = "+16135550123"


@pytest.fixture
def book(tmp_path):
    db = ContactsDB(tmp_path / "AddressBook-v22.abcddb")
    return db


def by_uid(records):
    return {r.uid: r for r in records}


def test_reads_contacts_with_names_and_handles(book, tmp_path):
    pk = book.contact("uid-1", first="Ada", last="Lovelace")
    book.phone(pk, "(613) 555-0123")
    book.email(pk, "Ada@Example.COM")
    records = read_db(book.done(), region="CA")
    assert len(records) == 1
    contact = records[0]
    assert contact.name == "Ada Lovelace"
    assert set(contact.handles) == {f"tel:{E164}", "mailto:ada@example.com"}


@pytest.mark.parametrize("fields, expected", [
    ({"first": "Ada", "last": "Lovelace"}, "Ada Lovelace"),
    ({"first": "Ada"}, "Ada"),
    ({"last": "Lovelace"}, "Lovelace"),
    ({"nickname": "Countess"}, "Countess"),
    ({"organization": "Analytical Engines"}, "Analytical Engines"),
    ({"first": "  Ada  ", "last": " Lovelace "}, "Ada Lovelace"),
    ({}, None),
])
def test_name_assembly(book, fields, expected):
    book.contact("uid-1", **fields)
    assert read_db(book.done())[0].name == expected


def test_groups_and_metadata_rows_are_not_contacts(book):
    book.contact("uid-person", first="Ada", entity=CONTACT_ENT)
    book.contact("uid-group", first="Friends", entity=GROUP_ENT)
    book.contact("uid-info", first="meta", entity=24)
    assert list(by_uid(read_db(book.done()))) == ["uid-person"]


def test_local_numbers_need_the_region(book):
    pk = book.contact("uid-1", first="Ada")
    book.phone(pk, "(613) 555-0123")
    path = book.done()
    assert set(read_db(path, region="CA")[0].handles) == {f"tel:{E164}"}
    assert set(read_db(path, region=None)[0].handles) == {"raw:(613) 555-0123"}


def test_all_contacts_phone_formats_normalize(book):
    pk = book.contact("uid-1", first="Ada")
    for number in ["+16135550123", "(613) 555-0123", "+1 (613) 555-0123", "6135550123",
                   "1 (613) 555-0123"]:
        book.phone(pk, number)
    contact = read_db(book.done(), region="CA")[0]
    assert set(contact.handles) == {f"tel:{E164}"}, "every format collapses to one key"


def test_missing_optional_tables_are_tolerated(tmp_path):
    """An older or trimmed AddressBook must not break the read."""
    path = tmp_path / "old.abcddb"
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE ZABCDRECORD (Z_PK INTEGER PRIMARY KEY, Z_ENT INTEGER, ZUNIQUEID TEXT,
            ZFIRSTNAME TEXT, ZLASTNAME TEXT, ZNICKNAME TEXT, ZORGANIZATION TEXT);
        INSERT INTO ZABCDRECORD VALUES (1, 22, 'uid-1', 'Ada', NULL, NULL, NULL);
    """)
    conn.commit()
    conn.close()
    records = read_db(path)
    assert [r.name for r in records] == ["Ada"]   # no Z_PRIMARYKEY, no phone table


def test_database_without_contacts_returns_nothing(tmp_path):
    path = tmp_path / "empty.abcddb"
    sqlite3.connect(path).execute("CREATE TABLE unrelated (x)").connection.close()
    assert read_db(path) == []


# --- loading into memory.db ------------------------------------------------------

@pytest.fixture
def mem(tmp_path):
    return open_memory(tmp_path / "memory.db")


def test_load_writes_contacts_and_handles(book, mem):
    pk = book.contact("uid-1", first="Ada", last="Lovelace")
    book.phone(pk, "(613) 555-0123", label="_$!<Mobile>!$_")
    book.contact("uid-2", first="No Handles")
    report = load_contacts(mem, [book.done()], region="CA")
    assert (report["contacts"], report["named"], report["with_handles"]) == (2, 2, 1)
    assert report["handles_by_kind"] == {"phone": 1}
    row = mem.execute("SELECT c.name, ch.key, ch.raw, ch.label FROM contacts c"
                      " JOIN contact_handles ch ON ch.contact_id = c.id").fetchone()
    assert tuple(row) == ("Ada Lovelace", f"tel:{E164}", "(613) 555-0123", "_$!<Mobile>!$_")
    assert "contacts" in format_report(report)


def test_same_contact_in_two_databases_is_merged_by_uid(tmp_path, mem):
    first = ContactsDB(tmp_path / "a.abcddb")
    pk = first.contact("shared-uid", first="Ada")
    first.phone(pk, E164)
    second = ContactsDB(tmp_path / "b.abcddb")
    pk2 = second.contact("shared-uid", first="Ada")
    second.email(pk2, "ada@example.com")

    report = load_contacts(mem, [first.done(), second.done()], region="CA")
    assert report["contacts"] == 1 and report["duplicates_merged"] == 1
    keys = {r[0] for r in mem.execute("SELECT key FROM contact_handles")}
    assert keys == {f"tel:{E164}", "mailto:ada@example.com"}
    sources = mem.execute("SELECT sources FROM contacts").fetchone()[0]
    assert sources == "a.abcddb,b.abcddb"


def test_empty_database_contributes_nothing(tmp_path, mem, book):
    """main.abcddb on this machine holds 2 rows and no handles."""
    book.contact("uid-1", first="Ada")
    empty = ContactsDB(tmp_path / "empty.abcddb").done()
    report = load_contacts(mem, [book.done(), empty], region="CA")
    assert report["databases_read"] == 2 and report["contacts"] == 1


def test_rerun_rebuilds_without_duplicates(book, mem):
    pk = book.contact("uid-1", first="Ada")
    book.phone(pk, E164)
    path = book.done()
    load_contacts(mem, [path], region="CA")
    load_contacts(mem, [path], region="CA")
    assert mem.execute("SELECT count(*) FROM contacts").fetchone()[0] == 1


def test_contact_db_paths_finds_only_abcddb(tmp_path):
    (tmp_path / "a.abcddb").touch()
    (tmp_path / "b.abcddb").touch()
    (tmp_path / "notes.txt").touch()
    assert [p.name for p in contact_db_paths(tmp_path)] == ["a.abcddb", "b.abcddb"]
    assert contact_db_paths(tmp_path / "missing") == []


def test_primary_key_metadata_without_contact_entity_reads_no_groups(tmp_path):
    path = tmp_path / "groups-only.abcddb"
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE Z_PRIMARYKEY (Z_ENT INTEGER PRIMARY KEY, Z_NAME TEXT);
        INSERT INTO Z_PRIMARYKEY VALUES (19, 'ABCDGroup');
        CREATE TABLE ZABCDRECORD (Z_PK INTEGER PRIMARY KEY, Z_ENT INTEGER, ZUNIQUEID TEXT,
            ZFIRSTNAME TEXT, ZLASTNAME TEXT, ZNICKNAME TEXT, ZORGANIZATION TEXT);
        INSERT INTO ZABCDRECORD VALUES (1, 19, 'group-1', 'Friends', NULL, NULL, NULL);
    """)
    conn.commit()
    conn.close()
    assert read_db(path) == []


def test_messaging_usernames_keep_their_service_namespace(book):
    pk = book.contact("uid-1", first="Ada")
    book.messaging(pk, "AdaUser", "Skype")
    contact = read_db(book.done())[0]
    identity = contact.handles["user:skype:adauser"][0]
    assert identity.kind == "username"


def test_messaging_phones_and_emails_remain_globally_meaningful(book):
    pk = book.contact("uid-1", first="Ada")
    book.messaging(pk, "+16135550123", "WhatsApp")
    book.messaging(pk, "ada@example.com", "FaceTime")
    contact = read_db(book.done())[0]
    assert set(contact.handles) == {f"tel:{E164}", "mailto:ada@example.com"}


def test_organization_only_card_is_classified_as_organization(book):
    pk = book.contact("uid-org", organization="Example Company")
    book.phone(pk, E164)
    contact = read_db(book.done())[0]
    assert contact.name == "Example Company"
    assert contact.kind == "organization"
