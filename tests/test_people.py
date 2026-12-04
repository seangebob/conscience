"""M2.3/M2.4/M2.5: handles become people, services stay out, the owner is one person."""

import pytest

from conscience.resolve.contacts import load_contacts
from conscience.resolve.handles import resolve_handles
from conscience.resolve.overrides import Overrides, OverridesError
from conscience.resolve.people import build_people, format_report
from conscience.demo.contactsdb import ContactsDB
from tests.fixtures.memdb import (
    T0, add_chat, add_handle, add_lost_sent, add_message, memory_db,
)

ADA, BOB = "+16135550123", "+16135550124"


@pytest.fixture
def mem(tmp_path):
    """memory.db with M1's tables, ready for handles to be added."""
    return memory_db(tmp_path / "memory.db")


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


def reciprocity(conn, key):
    conn.row_factory = None
    row = conn.execute(
        "SELECT direct_received, direct_sent, group_authored, group_broadcast,"
        " sent_unattributed, sent_complete FROM person_reciprocity pr"
        " JOIN person_handles ph ON ph.person_id = pr.person_id WHERE ph.key = ?", (key,)
    ).fetchone()
    return dict(zip(("received", "sent", "authored", "broadcast", "lost", "complete"), row))


def test_group_messages_you_sent_are_counted_for_every_member(mem):
    """person_messages cannot hold them — they were addressed to no one."""
    add_handle(mem, ADA)
    add_handle(mem, BOB)
    chat = add_chat(mem, [ADA, BOB])
    add_message(mem, chat_kind="group", chat_id=chat, from_me=1)
    add_message(mem, chat_kind="group", chat_id=chat, from_me=1)
    add_message(mem, sender=ADA, chat_kind="group", chat_id=chat)
    resolve_all(mem)

    assert mem.execute("SELECT count(*) FROM person_messages"
                       " WHERE chat_kind = 'group' AND is_from_me = 1").fetchone()[0] == 0
    ada, bob = reciprocity(mem, f"tel:{ADA}"), reciprocity(mem, f"tel:{BOB}")
    assert (ada["broadcast"], bob["broadcast"]) == (2, 2), "one message, both members"
    assert (ada["authored"], bob["authored"]) == (1, 0)
    assert (ada["sent"], ada["received"]) == (0, 0), "group traffic is not a direct reply"


def test_group_silence_is_not_a_one_way_relationship(mem):
    """Nothing direct passed either way, so there is no direction to report."""
    add_handle(mem, ADA)
    chat = add_chat(mem, [ADA])
    for _ in range(30):
        add_message(mem, sender=ADA, chat_kind="group", chat_id=chat)
    resolve_all(mem)
    assert reciprocity(mem, f"tel:{ADA}") == {
        "received": 0, "sent": 0, "authored": 30, "broadcast": 0, "lost": 0, "complete": 1}


def test_a_lost_recipient_makes_the_sent_side_untrustworthy(mem):
    """They wrote, nothing is recorded back, and replies were lost nearby."""
    add_handle(mem, ADA)
    for i in range(25):
        add_message(mem, sender=ADA, counterpart=ADA, ts=T0 + i * 60)
    add_lost_sent(mem, ts=T0 + 30)
    resolve_all(mem)
    ada = reciprocity(mem, f"tel:{ADA}")
    assert (ada["received"], ada["sent"], ada["lost"]) == (25, 0, 1)
    assert ada["complete"] == 0, "may not be called one-way"


def test_replies_of_your_own_keep_the_sent_side_trustworthy(mem):
    add_handle(mem, ADA)
    add_message(mem, sender=ADA, counterpart=ADA, ts=T0)
    add_message(mem, counterpart=ADA, from_me=1, ts=T0 + 60)
    add_lost_sent(mem, ts=T0 + 120)
    resolve_all(mem)
    ada = reciprocity(mem, f"tel:{ADA}")
    assert (ada["sent"], ada["lost"], ada["complete"]) == (1, 1, 1)


def test_a_lost_message_far_from_the_conversation_is_not_charged_to_it(mem):
    add_handle(mem, ADA)
    add_message(mem, sender=ADA, counterpart=ADA, ts=T0)
    add_lost_sent(mem, ts=T0 + 3 * 86_400)
    resolve_all(mem)
    assert reciprocity(mem, f"tel:{ADA}")["lost"] == 0


def test_one_lost_message_is_charged_to_everyone_it_could_belong_to(mem):
    """Deliberate: we do not know whose it was, so no one is cleared by it."""
    add_handle(mem, ADA)
    add_handle(mem, BOB)
    add_message(mem, sender=ADA, counterpart=ADA, ts=T0)
    add_message(mem, sender=BOB, counterpart=BOB, ts=T0 + 60)
    add_lost_sent(mem, ts=T0 + 120)
    resolve_all(mem)
    assert reciprocity(mem, f"tel:{ADA}")["lost"] == 1
    assert reciprocity(mem, f"tel:{BOB}")["lost"] == 1


def test_everyone_gets_a_reciprocity_row(mem):
    add_handle(mem, ADA)
    add_handle(mem, "262966")
    resolve_all(mem)
    assert (mem.execute("SELECT count(*) FROM person_reciprocity").fetchone()[0]
            == mem.execute("SELECT count(*) FROM persons").fetchone()[0])


def test_report_names_the_three_numbers_that_judge_the_resolution(mem):
    """Handles matched to a name, handles left anonymous, people with 2+ handles.

    Without the third, a wrong merge is invisible: it shows up as one person
    where there were two, and nothing else in the report moves.
    """
    add_handle(mem, ADA)
    add_handle(mem, BOB)
    add_handle(mem, "262966")
    report = resolve_all(mem)
    text = format_report(report)
    assert (report["named"], report["anonymous"]) == (0, 2)
    assert report["multi_handle_people"] == 0
    assert "2 anonymous" in text
    assert "people with >1 handle" in text and "organizations" in text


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
    monkeypatch.setattr("conscience.resolve.people._kind_for",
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
