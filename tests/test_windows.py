"""M5.2: conversations cut into windows, and embeddings that are only computed once."""

import numpy as np
import pytest

from conscience.retrieve import embed as embed_mod
from conscience.retrieve.embed import embed_windows, from_blob
from conscience.retrieve.windows import (
    MIN_WINDOW, SESSION_GAP, WINDOW, build_windows, split, text_hash, texts,
)
from conscience.resolve.contacts import load_contacts
from conscience.resolve.handles import resolve_handles
from conscience.resolve.people import build_people
from tests.fixtures.fake_embedder import FakeEmbedder
from tests.fixtures.memdb import T0, add_chat, add_handle, add_message, memory_db

ADA, BOB, ME, SHORT = "+16135550123", "+16135550124", "+16135550199", "262966"
MIN = 60


@pytest.fixture
def mem(tmp_path):
    conn = memory_db(tmp_path / "memory.db")
    add_handle(conn, ME, is_self=1)
    add_handle(conn, ADA)
    add_handle(conn, BOB)
    return conn


def resolve(conn):
    resolve_handles(conn, default_region="CA")
    load_contacts(conn, [], region="CA")
    build_people(conn)


def windowed(conn):
    resolve(conn)
    return build_windows(conn)


def talk(conn, raw, n, *, start=T0, every=MIN, prefix="line", **kw):
    """`n` direct messages with `raw`, alternating sides, `every` seconds apart."""
    return [add_message(conn, sender=None if i % 2 else raw, counterpart=raw,
                        from_me=i % 2, ts=start + i * every, text=f"{prefix} {i}", **kw)
            for i in range(n)]


def window_rows(conn):
    return conn.execute(
        "SELECT w.id, w.messages, group_concat(wm.message_id) FROM windows w"
        " JOIN window_messages wm ON wm.window_id = w.id GROUP BY w.id ORDER BY w.id").fetchall()


# --- how a conversation is cut ---------------------------------------------------

@pytest.mark.parametrize("n, sizes", [
    (1, [1]), (2, [2]), (5, [5]), (6, [3, 3]), (7, [4, 3]), (8, [5, 3]),
    (10, [5, 5]), (11, [5, 3, 3]), (12, [5, 4, 3]), (16, [5, 5, 3, 3]),
])
def test_split(n, sizes):
    assert split(n) == sizes


def test_split_never_strands_a_message_it_could_have_kept_company():
    for n in range(1, 200):
        sizes = split(n)
        assert sum(sizes) == n
        assert all(1 <= s <= WINDOW for s in sizes)
        if n >= MIN_WINDOW:
            assert min(sizes) >= MIN_WINDOW, n


def test_adding_a_message_changes_at_most_the_last_two_windows():
    """What keeps re-runs cheap: earlier windows keep their text, so their cache hit."""
    for n in range(1, 200):
        before, after = split(n), split(n + 1)
        keep = max(len(before) - 2, 0)
        assert after[:keep] == before[:keep], n


def test_a_conversation_is_cut_into_windows_in_order(mem):
    ids = talk(mem, ADA, 7)
    report = windowed(mem)
    assert report["windows"] == 2 and report["sizes"][4] == 1 and report["sizes"][3] == 1
    rows = window_rows(mem)
    assert [r[1] for r in rows] == [4, 3]
    assert [int(i) for r in rows for i in r[2].split(",")] == ids


def test_an_hour_of_silence_ends_a_conversation_and_exactly_an_hour_does_not(mem):
    talk(mem, ADA, 2, start=T0)
    talk(mem, ADA, 2, start=T0 + MIN + SESSION_GAP, prefix="same")      # gap of exactly 1h
    talk(mem, ADA, 2, start=T0 + 3 * MIN + 2 * SESSION_GAP + 1, prefix="later")
    report = windowed(mem)
    assert report["conversations"] == 2
    assert [r[1] for r in window_rows(mem)] == [4, 2]


def test_a_person_is_one_conversation_across_chats_and_without_one(mem):
    """434 real direct messages have no chat at all; the same person on SMS and
    iMessage is one conversation. Keying by chat would split or lose them."""
    chat = add_chat(mem, [ADA], kind="direct")
    add_message(mem, sender=ADA, counterpart=ADA, ts=T0, chat_id=chat, text="on imessage")
    add_message(mem, from_me=1, counterpart=ADA, ts=T0 + MIN, chat_id=None,
                chat_link="unlinked", text="replied by sms")
    add_message(mem, sender=ADA, counterpart=ADA, ts=T0 + 2 * MIN, chat_id=chat, text="back")
    report = windowed(mem)
    assert report["windows"] == 1 and report["streams_direct"] == 1
    assert window_rows(mem)[0][1] == 3


def test_a_group_window_is_the_room_you_included(mem):
    room = add_chat(mem, [ADA, BOB])
    add_message(mem, sender=ADA, chat_kind="group", chat_id=room, ts=T0, text="who is in")
    add_message(mem, from_me=1, chat_kind="group", chat_id=room, ts=T0 + MIN, text="me")
    add_message(mem, sender=BOB, chat_kind="group", chat_id=room, ts=T0 + 2 * MIN, text="me too")
    report = windowed(mem)
    assert report["streams_group"] == 1 and report["windows"] == 1
    w = mem.execute("SELECT chat_kind, chat_id, person_id, messages, from_me FROM windows").fetchone()
    assert tuple(w) == ("group", room, None, 3, 1)


def test_direct_and_group_are_never_one_window(mem):
    room = add_chat(mem, [ADA, BOB])
    add_message(mem, sender=ADA, counterpart=ADA, ts=T0, text="direct")
    add_message(mem, sender=ADA, chat_kind="group", chat_id=room, ts=T0 + 1, text="group")
    assert windowed(mem)["windows"] == 2


def test_unlinked_group_messages_are_counted_without_blocking_other_conversations(mem):
    from conscience.retrieve.verify import check_every_message_is_in_one_window

    valid = talk(mem, ADA, 3)
    for raw in (ADA, BOB):
        add_message(mem, sender=raw, chat_kind="group", chat_id=None,
                    chat_link="unlinked", text="the room was lost")
    report = windowed(mem)
    assert report["skipped_no_chat"] == 2
    assert report["messages_with_text"] == 5
    assert report["windowed"] == 3
    assert [r[0] for r in mem.execute("SELECT message_id FROM window_messages ORDER BY position")] == valid
    assert check_every_message_is_in_one_window(mem).ok


def test_what_is_not_windowed_is_counted_with_the_reason(mem):
    add_handle(mem, SHORT)
    talk(mem, ADA, 3)
    add_message(mem, sender=ADA, counterpart=ADA, ts=T0 + 10 * MIN, text=None)   # a photo
    add_message(mem, sender=SHORT, counterpart=SHORT, ts=T0, text="your code is 1234")
    add_message(mem, from_me=1, chat_link="unlinked", ts=T0, text="to whom?",
                unknown_recipient=True)
    report = windowed(mem)
    assert report["messages_with_text"] == 5
    assert report["windowed"] == 3
    assert report["skipped_not_a_person"] == 1
    assert report["skipped_no_person"] == 1
    total, = mem.execute("SELECT count(*) FROM window_messages").fetchone()
    assert total == report["windowed"]


def test_a_windows_hash_is_the_hash_of_its_text(mem):
    talk(mem, ADA, 4)
    windowed(mem)
    by_hash = texts(mem)
    assert len(by_hash) == 1
    (digest, text), = by_hash.items()
    assert text == "line 0\nline 1\nline 2\nline 3"
    assert digest == text_hash(text)
    assert mem.execute("SELECT text_hash FROM windows").fetchone()[0] == digest


def test_rebuilding_replaces_the_windows(mem):
    talk(mem, ADA, 4)
    windowed(mem)
    build_windows(mem)
    assert mem.execute("SELECT count(*) FROM windows").fetchone()[0] == 1


# --- the cache -------------------------------------------------------------------

def test_first_run_embeds_each_distinct_text_once(mem):
    talk(mem, ADA, 4)
    talk(mem, BOB, 4)     # the same four lines: one text, one vector
    windowed(mem)
    fake = FakeEmbedder()
    report = embed_windows(mem, fake)
    assert report["windows"] == 2 and report["needed"] == 1
    assert report["embedded"] == 1 and len(fake.embedded) == 1


def test_a_second_run_embeds_nothing(mem):
    talk(mem, ADA, 12)
    windowed(mem)
    embed_windows(mem, FakeEmbedder())
    again = FakeEmbedder()
    report = embed_windows(mem, again)
    assert report["embedded"] == 0 and report["reused"] == report["needed"] == 3
    assert again.embedded == []


def test_new_messages_embed_only_the_windows_they_changed(mem):
    """The milestone's bar: re-running after adding messages only embeds the new ones."""
    talk(mem, ADA, 20)                                              # 4 windows of 5
    talk(mem, BOB, 5)
    windowed(mem)
    embed_windows(mem, FakeEmbedder())

    talk(mem, ADA, 1, start=T0 + 20 * MIN, prefix="new")            # joins Ada's conversation
    talk(mem, BOB, 3, start=T0 + 10 * SESSION_GAP, prefix="fresh")  # a new one with Bob
    build_windows(mem)
    fake = FakeEmbedder()
    report = embed_windows(mem, fake)
    # Ada's 21 messages are windows of 5, 5, 5, 3, 3: the last two changed.
    # Bob's new conversation is one more. Nothing else is recomputed.
    assert report["embedded"] == 3
    assert all("new 0" in t or "fresh" in t or "line 15" in t for t in fake.embedded)


def test_the_cache_does_not_care_what_the_messages_are_numbered(mem):
    """Re-ingesting hands out message ids afresh. A cache keyed by id would
    re-embed everything; one keyed by text re-embeds nothing."""
    talk(mem, ADA, 10)
    windowed(mem)
    embed_windows(mem, FakeEmbedder())
    rows = mem.execute("SELECT source, source_id, chat_id, chat_kind, chat_link, is_from_me,"
                       " sender, counterpart, ts_unix, ts_utc, text, text_source,"
                       " has_attachment FROM messages ORDER BY id").fetchall()
    mem.execute("DELETE FROM window_messages")
    mem.execute("DELETE FROM messages")
    mem.executemany("INSERT INTO messages (id, source, source_id, chat_id, chat_kind, chat_link,"
                    " is_from_me, sender, counterpart, ts_unix, ts_utc, text, text_source,"
                    " has_attachment) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [(1000 + i, *r) for i, r in enumerate(reversed(rows))])
    windowed(mem)
    fake = FakeEmbedder()
    assert embed_windows(mem, fake)["embedded"] == 0 and fake.embedded == []


def test_rebuilding_m1_or_m2_keeps_the_cache_and_drops_the_windows(mem):
    from conscience.ingest.pipeline import SCHEMA as M1_SCHEMA

    talk(mem, ADA, 5)
    windowed(mem)
    embed_windows(mem, FakeEmbedder())
    resolve(mem)                              # M2 again: must not trip a foreign key
    assert "windows" not in tables(mem)
    assert "embedding_cache" in tables(mem)
    windowed(mem)
    for stmt in M1_SCHEMA:                    # what ingest runs first
        mem.execute(stmt)
    assert "windows" not in tables(mem)
    assert mem.execute("SELECT count(*) FROM embedding_cache").fetchone()[0] == 1


def tables(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_the_cache_is_left_out_of_every_teardown_on_purpose():
    """The one derived store that must survive M1 and M2 — and only that one."""
    import re

    from conscience.derived import DERIVED_OBJECTS
    from conscience.retrieve import PERSISTENT
    from conscience.retrieve.embed import CACHE_SCHEMA

    created = {re.match(r"\s*CREATE TABLE IF NOT EXISTS (\w+)", stmt).group(1)
               for stmt in CACHE_SCHEMA}
    assert created == set(PERSISTENT)
    assert not created & {name for _, name in DERIVED_OBJECTS}


def test_vectors_that_no_window_needs_are_removed(mem):
    """Nothing about a message outlives it: delete the messages, lose the vector."""
    talk(mem, ADA, 5)
    talk(mem, BOB, 5, prefix="other")
    windowed(mem)
    embed_windows(mem, FakeEmbedder())
    mem.execute("INSERT INTO embedding_cache VALUES ('an-old-model@0', 'x', 3, x'00')")
    mem.execute("DELETE FROM window_messages")
    mem.execute("DELETE FROM messages WHERE text LIKE 'other%'")
    windowed(mem)
    report = embed_windows(mem, FakeEmbedder())
    assert report["pruned"] == 2          # Bob's window, and the other model's vector
    assert mem.execute("SELECT count(*) FROM embedding_cache").fetchone()[0] == 1


def test_an_interrupted_run_keeps_what_it_finished(mem, monkeypatch):
    monkeypatch.setattr(embed_mod, "BATCH", 2)
    for i in range(5):
        talk(mem, ADA, 3, start=T0 + i * 2 * SESSION_GAP, prefix=f"conv{i}")
    windowed(mem)
    with pytest.raises(KeyboardInterrupt):
        embed_windows(mem, FakeEmbedder(fail_after=3))
    assert mem.execute("SELECT count(*) FROM embedding_cache").fetchone()[0] == 2
    fake = FakeEmbedder()
    assert embed_windows(mem, fake)["embedded"] == 3


def test_vectors_are_stored_as_the_model_gave_them(mem):
    talk(mem, ADA, 3)
    windowed(mem)
    fake = FakeEmbedder()
    embed_windows(mem, fake)
    text, = texts(mem).values()
    blob, = mem.execute("SELECT vector FROM embedding_cache").fetchone()
    assert np.array_equal(from_blob(blob), fake.encode([text])[0])


def test_each_run_is_logged_with_its_timing(mem):
    talk(mem, ADA, 5)
    windowed(mem)
    embed_windows(mem, FakeEmbedder())
    embed_windows(mem, FakeEmbedder())
    runs = mem.execute("SELECT needed, embedded, reused, seconds FROM embedding_runs"
                       " ORDER BY rowid").fetchall()
    assert [tuple(r)[:3] for r in runs] == [(1, 1, 0), (1, 0, 1)]
    assert all(r[3] >= 0 for r in runs)


def test_windows_longer_than_the_model_reads_are_counted(mem):
    add_message(mem, sender=ADA, counterpart=ADA, ts=T0, text=" ".join(["word"] * 30))
    talk(mem, ADA, 2, start=T0 + 2 * SESSION_GAP)      # a second, short window
    windowed(mem)
    report = embed_windows(mem, FakeEmbedder())
    assert report["needed"] == 2 and report["cut_short"] == 1


def test_another_models_vector_for_the_same_text_is_a_miss(mem):
    """A vector is only reusable if the model that made it is the one pinned."""
    class Upgraded(FakeEmbedder):
        model_id = "fake-embedder@newer"

    talk(mem, ADA, 5)
    windowed(mem)
    embed_windows(mem, FakeEmbedder())
    newer = Upgraded()
    report = embed_windows(mem, newer)
    assert report["embedded"] == 1 and len(newer.embedded) == 1
    assert report["pruned"] == 1          # the old model's copy, which nothing will read
    assert [r[0] for r in mem.execute("SELECT model FROM embedding_cache")] == [newer.model_id]


# --- the command -------------------------------------------------------------------

def test_retrieve_without_a_model_says_how_to_get_one(tmp_path, monkeypatch, capsys):
    from conscience.__main__ import main
    from conscience.retrieve import model

    monkeypatch.setattr(model, "MODEL_DIR", tmp_path / "no-model")
    assert main(["retrieve"]) == 1
    assert "fetch_model.py" in capsys.readouterr().err


def test_retrieve_before_ingest_points_at_ingest(tmp_path, monkeypatch, capsys):
    import conscience.db
    from conscience.__main__ import main

    monkeypatch.setattr(embed_mod, "Embedder", FakeEmbedder)
    monkeypatch.setattr(conscience.db, "MEMORY_DB", tmp_path / "memory.db")
    assert main(["retrieve"]) == 1
    assert "conscience ingest" in capsys.readouterr().err
