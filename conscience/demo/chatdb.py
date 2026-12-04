"""Build synthetic chat.db files with the real schema's relevant columns."""

import sqlite3
from pathlib import Path

from conscience.demo.blobs import make_blob

APPLE_EPOCH = 978_307_200

SCHEMA = """
CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT NOT NULL, service TEXT,
                     country TEXT, uncanonicalized_id TEXT, person_centric_id TEXT);
CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, guid TEXT, chat_identifier TEXT, style INTEGER,
                   display_name TEXT, service_name TEXT);
CREATE TABLE chat_handle_join (chat_id INTEGER, handle_id INTEGER);
CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER, message_date INTEGER);
CREATE TABLE message (ROWID INTEGER PRIMARY KEY, guid TEXT, text TEXT, attributedBody BLOB,
    date INTEGER, is_from_me INTEGER DEFAULT 0, handle_id INTEGER DEFAULT 0, service TEXT,
    cache_has_attachments INTEGER DEFAULT 0, cache_roomnames TEXT,
    associated_message_type INTEGER DEFAULT 0, item_type INTEGER DEFAULT 0,
    balloon_bundle_id TEXT);
"""


def ns(unix: int) -> int:
    """A unix timestamp in chat.db's modern encoding (ns since 2001)."""
    return (unix - APPLE_EPOCH) * 1_000_000_000


class ChatDB:
    def __init__(self, path: Path):
        self.path = path
        self.conn = sqlite3.connect(path)
        self.conn.executescript(SCHEMA)
        self._next = 1

    def handle(self, rowid: int, ident: str, service: str = "iMessage", country: str = "ca"):
        self.conn.execute(
            "INSERT INTO handle (ROWID, id, service, country) VALUES (?, ?, ?, ?)",
            (rowid, ident, service, country))

    def chat(self, rowid: int, style: int, members: list[int], identifier: str | None = None,
             name: str | None = None, service: str = "iMessage"):
        self.conn.execute("INSERT INTO chat VALUES (?, ?, ?, ?, ?, ?)",
                          (rowid, f"chat-guid-{rowid}", identifier or f"chat{rowid}", style, name, service))
        self.conn.executemany("INSERT INTO chat_handle_join VALUES (?, ?)", [(rowid, h) for h in members])

    def message(self, *, chat: int | None, date: int, text: str | None = None, blob: bytes | None = None,
                from_me: bool = False, handle: int = 0, service: str = "iMessage",
                attachment: bool = False, roomname: str | None = None, assoc: int = 0,
                item_type: int = 0, blob_text: str | None = None, extra_chats: tuple = ()) -> int:
        rowid = self._next
        self._next += 1
        if blob is None and blob_text is not None:
            blob = make_blob(blob_text)
        self.conn.execute(
            "INSERT INTO message (ROWID, guid, text, attributedBody, date, is_from_me, handle_id, service,"
            " cache_has_attachments, cache_roomnames, associated_message_type, item_type)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (rowid, f"msg-guid-{rowid}", text, blob, date, int(from_me), handle, service,
             int(attachment), roomname, assoc, item_type))
        for c in ([chat] if chat is not None else []) + list(extra_chats):
            self.conn.execute("INSERT INTO chat_message_join VALUES (?, ?, ?)", (c, rowid, date))
        return rowid

    def done(self) -> Path:
        self.conn.commit()
        self.conn.close()
        return self.path
