"""The iMessage reader: which room an unlinked message belongs to, messages with
no date, and one pass over chat_message_join instead of two lookups a message."""

import pytest

from conscience.demo.chatdb import ChatDB, ns
from conscience.sources.imessage import (APPLE_EPOCH, SOURCE_QUERY, STYLE_DIRECT, STYLE_GROUP,
                                       IMessageSource)

T = 1_730_000_000


def read(db):
    data = IMessageSource(db.conn).read()
    return data, {m.text: m for m in data.messages}


@pytest.fixture
def db(tmp_path):
    db = ChatDB(tmp_path / "chat.db")
    db.handle(1, "+16135550123")
    db.handle(2, "+16135550124")
    yield db
    db.done()


# --- an unlinked message's room ----------------------------------------------------------

def test_two_rooms_on_one_transport_leave_the_room_unknown(db):
    db.chat(1, STYLE_GROUP, [1, 2], "shared-identifier", service="iMessage")
    db.chat(2, STYLE_GROUP, [1, 2], "shared-identifier", service="iMessage")
    db.message(chat=None, date=ns(T), text="which room?", handle=1,
               roomname="shared-identifier", service="iMessage")
    _, by = read(db)
    m = by["which room?"]
    assert (m.chat_source_id, m.chat_link, m.chat_kind) == (None, "unlinked", "group")


def test_one_room_on_another_transport_is_not_the_room(db):
    """An SMS cannot be in a room that is iMessage only: the room stays unknown."""
    db.chat(1, STYLE_GROUP, [1, 2], "only-room", service="iMessage")
    db.message(chat=None, date=ns(T), text="sent by SMS", handle=1,
               roomname="only-room", service="SMS")
    db.message(chat=None, date=ns(T + 1), text="sent by iMessage", handle=1,
               roomname="only-room", service="iMessage")
    _, by = read(db)
    assert (by["sent by SMS"].chat_source_id, by["sent by SMS"].chat_link) == (None, "unlinked")
    assert (by["sent by iMessage"].chat_source_id, by["sent by iMessage"].chat_link) == (
        "1", "inferred")


@pytest.mark.parametrize("room_services", [("iMessage",), (None, "iMessage"), (None,)])
def test_a_message_with_no_transport_is_put_in_no_room(db, room_services):
    """Without the message's transport nothing says which room it was in, even
    where one room also has none."""
    for i, service in enumerate(room_services, 1):
        db.chat(i, STYLE_GROUP, [1, 2], "shared-identifier", service=service)
    db.message(chat=None, date=ns(T), text="no transport", handle=1,
               roomname="shared-identifier", service=None)
    _, by = read(db)
    assert by["no transport"].chat_source_id is None


def test_the_transport_picks_between_rooms_sharing_an_identifier(db):
    db.chat(1, STYLE_GROUP, [1, 2], "shared-identifier", service="iMessage")
    db.chat(2, STYLE_GROUP, [1, 2], "shared-identifier", service="SMS")
    db.message(chat=None, date=ns(T), text="over iMessage", handle=1,
               roomname="shared-identifier", service="iMessage")
    db.message(chat=None, date=ns(T + 1), text="over SMS", handle=1,
               roomname="shared-identifier", service="SMS")
    _, by = read(db)
    assert (by["over iMessage"].chat_source_id, by["over SMS"].chat_source_id) == ("1", "2")


# --- linked, unlinked and doubly linked rows, through the one join ------------------------

def test_links_are_counted_once_per_message(db):
    db.chat(1, STYLE_DIRECT, [1], identifier="+16135550123")
    db.chat(2, STYLE_GROUP, [1, 2], "room")
    db.message(chat=1, date=ns(T), text="linked once", handle=1)
    db.message(chat=None, date=ns(T + 1), text="not linked", handle=1)
    db.message(chat=1, date=ns(T + 2), text="linked twice", handle=1, extra_chats=(2,),
               roomname="room")
    _, by = read(db)
    assert (by["linked once"].chat_link, by["linked once"].chat_source_id) == ("linked", "1")
    assert by["not linked"].chat_link == "inferred"           # its sender's only direct chat
    assert "multi_chat" in by["linked twice"].misses
    assert by["linked twice"].chat_source_id == "2"           # re-resolved from its room


def test_the_source_query_has_no_lookup_per_message(db):
    plan = " ".join(r[-1] for r in db.conn.execute(f"EXPLAIN QUERY PLAN {SOURCE_QUERY}"))
    assert "CORRELATED" not in plan


def test_an_index_on_the_join_table_changes_nothing_read(db):
    db.chat(1, STYLE_DIRECT, [1], identifier="+16135550123")
    db.chat(2, STYLE_GROUP, [1, 2], "room")
    for i in range(60):
        db.message(chat=[1, 2, None][i % 3], date=ns(T + i), text=f"m{i}", handle=1 + i % 2,
                   roomname="room" if i % 3 == 1 else None,
                   extra_chats=(2,) if i % 7 == 0 and i % 3 == 0 else ())
    without = read(db)[0].messages
    db.conn.execute("CREATE INDEX cmj_message ON chat_message_join (message_id)")
    assert read(db)[0].messages == without


# --- dates ---------------------------------------------------------------------------------

def test_a_message_with_no_date_is_skipped_and_recorded(db):
    db.chat(1, STYLE_DIRECT, [1], identifier="+16135550123")
    undated = db.message(chat=1, date=None, text="when?", handle=1)
    db.message(chat=1, date=ns(T), text="dated", handle=1)
    data, by = read(db)
    assert set(by) == {"dated"}
    assert (str(undated), "no_timestamp") in data.skipped
    assert data.counts["skipped_no_timestamp"] == 1


def test_both_encodings_still_give_the_same_instant(db):
    db.chat(1, STYLE_DIRECT, [1], identifier="+16135550123")
    db.message(chat=1, date=T - APPLE_EPOCH, text="seconds", handle=1)
    db.message(chat=1, date=ns(T), text="nanoseconds", handle=1)
    _, by = read(db)
    assert by["seconds"].ts_unix == by["nanoseconds"].ts_unix == T


def test_a_date_of_zero_is_a_date(db):
    """0 is Apple's epoch itself, a value like any other (as apple_time_to_unix
    reads it): only a missing date is no date."""
    db.chat(1, STYLE_DIRECT, [1], identifier="+16135550123")
    db.message(chat=1, date=0, text="at the epoch", handle=1)
    data, by = read(db)
    assert by["at the epoch"].ts_unix == APPLE_EPOCH and not data.skipped
