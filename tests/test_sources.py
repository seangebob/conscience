"""The pipeline must accept any source, not just iMessage."""

import sqlite3

import pytest

from conscience.db import open_memory, open_snapshot
from conscience.ingest.pipeline import SCHEMA_VERSION, ingest
from conscience.sources.base import ChatRecord, MessageRecord, Source, SourceData
from conscience.sources.imessage import IMessageSource, STYLE_DIRECT
from conscience.demo.chatdb import ChatDB, ns

T0 = 1_700_000_000


class FakeSource:
    """A minimal second source — deliberately reusing ids 1, 2 to force collisions."""

    def __init__(self, name="whatsapp_export", handle="+15559999999"):
        self.name = name
        self.handle = handle

    def read(self) -> SourceData:
        return SourceData(
            chats=[ChatRecord(source_id="1", kind="direct", members=(self.handle,),
                              transport="whatsapp"),
                   ChatRecord(source_id="2", kind="group", members=(self.handle, "+15558888888"),
                              name="hikers")],
            messages=[
                MessageRecord(source_id="1", ts_unix=T0, is_from_me=False, chat_kind="direct",
                              chat_link="linked", chat_source_id="1", sender=self.handle,
                              counterpart=self.handle, text="hello from elsewhere",
                              text_source="text", transport="whatsapp"),
                MessageRecord(source_id="2", ts_unix=T0 + 60, is_from_me=True, chat_kind="group",
                              chat_link="linked", chat_source_id="2", text=None,
                              text_source="none", misses=("no_text",)),
                MessageRecord(source_id="3", ts_unix=T0 + 90, is_from_me=False, chat_kind="direct",
                              chat_link="unlinked", sender="+15557777777",
                              counterpart="+15557777777", text="no chat", text_source="text"),
            ],
            counts={"source_rows": 3},
            skipped=[("99", "unknown_sender")],
        )


@pytest.fixture
def imessage(tmp_path):
    db = ChatDB(tmp_path / "chat.db")
    db.handle(1, "+15550000001")
    db.chat(1, STYLE_DIRECT, [1])      # same source_id "1" as FakeSource's chat
    db.message(chat=1, date=ns(T0), handle=1, text="hello from imessage")
    return IMessageSource(open_snapshot(db.done()))


def test_source_protocol_is_satisfied(imessage):
    assert isinstance(imessage, Source) and isinstance(FakeSource(), Source)


def test_two_sources_coexist_without_id_collisions(imessage, tmp_path):
    mem = open_memory(tmp_path / "memory.db")
    report = ingest([imessage, FakeSource()], mem)
    mem.row_factory = sqlite3.Row

    assert report["sources"] == ["imessage_mac", "whatsapp_export"]
    assert report["messages"] == 4          # 1 iMessage + 3 fake
    assert report["chats"] == 3             # 1 + 2
    assert report["handles"] == 4           # 1 iMessage + 3 fake/inferred

    # Both sources used source_id "1"; the ids we assign must stay distinct.
    ids = {(r["source"], r["source_id"]): r["id"] for r in mem.execute("SELECT * FROM messages")}
    assert len(set(ids.values())) == len(ids)
    assert ids[("imessage_mac", "1")] != ids[("whatsapp_export", "1")]

    # Each message points at its own source's chat.
    for (source, _), mid in ids.items():
        chat = mem.execute("SELECT c.source FROM messages m JOIN chats c ON c.id = m.chat_id"
                           " WHERE m.id = ?", (mid,)).fetchone()
        assert chat is None or chat["source"] == source


def test_per_source_misses_and_skips_are_attributed(imessage, tmp_path):
    mem = open_memory(tmp_path / "memory.db")
    ingest([imessage, FakeSource()], mem)
    rows = {(r[0], r[1], r[2]) for r in mem.execute(
        "SELECT source, source_id, reason FROM ingest_misses")}
    assert ("whatsapp_export", "2", "no_text") in rows
    assert ("whatsapp_export", "99", "unknown_sender") in rows
    skipped = mem.execute("SELECT message_id FROM ingest_misses WHERE source_id = '99'").fetchone()
    assert skipped[0] is None, "a skipped row has no message to point at"


def test_unknown_chat_reference_leaves_message_unlinked(tmp_path):
    class Dangling(FakeSource):
        def read(self):
            data = super().read()
            data.messages = [MessageRecord(
                source_id="7", ts_unix=T0, is_from_me=False, chat_kind="direct",
                chat_link="linked", chat_source_id="does-not-exist", sender="+15551112222",
                counterpart="+15551112222", text="hi", text_source="text")]
            return data

    mem = open_memory(tmp_path / "memory.db")
    ingest(Dangling(), mem)
    assert mem.execute("SELECT chat_id FROM messages").fetchone()[0] is None


def test_group_members_are_written_per_source(imessage, tmp_path):
    mem = open_memory(tmp_path / "memory.db")
    ingest([imessage, FakeSource()], mem)
    members = [tuple(r) for r in mem.execute(
        "SELECT c.source, count(*) FROM chat_members cm JOIN chats c ON c.id = cm.chat_id"
        " GROUP BY 1 ORDER BY 1")]
    assert members == [("imessage_mac", 1), ("whatsapp_export", 3)]


def test_old_schema_is_rebuilt_not_migrated(tmp_path):
    """memory.db is derived, so a stale layout is dropped rather than migrated."""
    path = tmp_path / "memory.db"
    stale = open_memory(path)
    stale.execute("CREATE TABLE ingest_runs (run_at TEXT, old_column TEXT)")
    stale.execute("INSERT INTO ingest_runs VALUES ('then', 'x')")
    stale.commit()
    stale.close()

    mem = open_memory(path)
    ingest(FakeSource(), mem)
    assert mem.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    columns = {r[1] for r in mem.execute("PRAGMA table_info(ingest_runs)")}
    assert "sources" in columns and "old_column" not in columns
    assert mem.execute("SELECT count(*) FROM ingest_runs").fetchone()[0] == 1


def test_handles_are_captured_with_their_region(imessage, tmp_path):
    mem = open_memory(tmp_path / "memory.db")
    ingest(imessage, mem)
    rows = [tuple(r) for r in mem.execute("SELECT raw, region FROM handles ORDER BY raw")]
    assert rows == [("+15550000001", "CA")]


def test_handle_table_without_country_column_still_ingests(tmp_path):
    """`country` arrived in a later macOS; an older chat.db must not break ingestion."""
    path = tmp_path / "old.db"
    db = ChatDB(path)
    db.conn.executescript("DROP TABLE handle; CREATE TABLE handle (ROWID INTEGER PRIMARY KEY,"
                          " id TEXT NOT NULL);")
    db.conn.execute("INSERT INTO handle (ROWID, id) VALUES (1, '+15550000001')")
    db.chat(1, STYLE_DIRECT, [1])
    db.message(chat=1, date=ns(T0), handle=1, text="hi")
    mem = open_memory(tmp_path / "memory.db")
    report = ingest(IMessageSource(open_snapshot(db.done())), mem)
    assert report["messages"] == 1
    assert [tuple(r) for r in mem.execute("SELECT raw, region FROM handles")] == [("+15550000001", None)]


def test_reingest_invalidates_all_m2_tables(imessage, tmp_path):
    """A rebuild must not leave any stale M2 object pointing at old handles."""
    from conscience.resolve.contacts import load_contacts
    from conscience.resolve.handles import resolve_handles
    from conscience.resolve.people import build_people
    from conscience.resolve.suggest import suggest_merges

    mem = open_memory(tmp_path / "memory.db")
    ingest(imessage, mem)
    resolve_handles(mem)
    load_contacts(mem, [])
    build_people(mem)
    suggest_merges(mem)
    for name in ("handle_keys", "contacts", "contact_handles", "persons",
                 "person_handles", "merge_suggestions"):
        assert mem.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()[0] == 1

    ingest(FakeSource(), mem)

    for name in ("handle_keys", "contacts", "contact_handles", "persons",
                 "person_handles", "merge_suggestions"):
        assert mem.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()[0] == 0, f"stale M2 table survived re-ingest: {name}"
