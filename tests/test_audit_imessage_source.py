"""The iMessage reader records attribution and timestamps only when supported."""

from conscience.demo.chatdb import APPLE_EPOCH, ChatDB, ns
from conscience.sources.imessage import IMessageSource, STYLE_DIRECT, STYLE_GROUP


def test_an_orphan_room_is_disambiguated_by_transport(tmp_path):
    db = ChatDB(tmp_path / "chat.db")
    db.handle(1, "+16135550123")
    db.chat(1, STYLE_GROUP, [1], "shared-identifier", service="iMessage")
    db.chat(2, STYLE_GROUP, [1], "shared-identifier", service="SMS")
    db.message(chat=None, date=ns(1_730_000_000), text="Fixture orphan", handle=1,
               roomname="shared-identifier", service="iMessage")

    message, = IMessageSource(db.conn).read().messages

    assert message.chat_source_id == "1"
    db.done()


def test_a_missing_timestamp_does_not_create_an_apple_epoch_message(tmp_path):
    db = ChatDB(tmp_path / "chat.db")
    db.handle(1, "+16135550123")
    db.chat(1, STYLE_DIRECT, [1], identifier="+16135550123")
    db.message(chat=1, date=None, text="Fixture without a timestamp", handle=1)

    data = IMessageSource(db.conn).read()

    assert all(message.ts_unix != APPLE_EPOCH for message in data.messages)
    db.done()
