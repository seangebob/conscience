"""A small history that has everything M5 and M6 read: a direct relationship
that fades (so M4 dates a change), a group relationship, a place, windows and
their vectors. Built by the real pipeline, not written as rows by hand."""

import pytest

from conscience.graph.ner import SCHEMA as PLACE_SCHEMA
from conscience.resolve.contacts import load_contacts
from conscience.resolve.handles import resolve_handles
from conscience.resolve.people import build_people
from conscience.retrieve.embed import embed_windows
from conscience.retrieve.windows import build_windows
from conscience.signal.frequency import WEEK, build_series
from conscience.signal.shapes import build_shapes
from tests.fixtures.fake_embedder import FakeEmbedder
from tests.fixtures.memdb import add_chat, add_handle, add_message, memory_db

ADA, BOB, ME = "+16135550123", "+16135550124", "+16135550199"
MONDAY = 1_704_067_200          # 2024-01-01, a Monday
FAKE = FakeEmbedder.model_id
TOPICS = ["dinner plans for friday night downtown", "the new job and the long commute",
          "moving apartments next month finally", "that concert was unbelievable honestly",
          "trip planning flights hotels and the itinerary", "exam season studying all week",
          "birthday party ideas and who to invite", "car trouble again the mechanic called"]


def resolve(conn):
    resolve_handles(conn, default_region="CA")
    load_contacts(conn, [], region="CA")
    build_people(conn)


def places(conn, message_ids):
    """M3's place tables, holding one kept place mentioned in the given messages."""
    for stmt in PLACE_SCHEMA:
        conn.execute(stmt)
    conn.execute("INSERT INTO place_candidates VALUES ('toronto', 'GPE', ?, ?, 1, ?, ?, ?, 0, 0,"
                 " 1, NULL)", (len(message_ids),) * 5)
    conn.executemany("INSERT INTO place_mentions VALUES ('toronto', ?)",
                     [(m,) for m in message_ids])


@pytest.fixture
def story(tmp_path):
    """Ada, talked to directly most days for 20 weeks and then not at all — a
    fade M4 dates — and Bob, who writes in a group for 40 weeks. Before Bob's
    first word, Ada and you trade a few lines in the same group: the room's
    earliest window, and not Bob's."""
    conn = memory_db(tmp_path / "memory.db")
    for raw in (ME, ADA, BOB):
        add_handle(conn, raw, is_self=int(raw == ME))
    room = add_chat(conn, [ADA, BOB])
    ada = []
    for week in range(20):
        for day in range(3):
            start = MONDAY + week * WEEK + day * 86_400
            for i in range(3):
                ada.append(add_message(
                    conn, sender=None if i == 1 else ADA, counterpart=ADA, from_me=int(i == 1),
                    ts=start + i * 60, text=f"{TOPICS[(week + day) % 8]} {week} {day} {i}"))
    add_message(conn, sender=ADA, chat_kind="group", chat_id=room, ts=MONDAY + 3600,
                text="anyone around this weekend for the lake trip")
    add_message(conn, from_me=1, chat_kind="group", chat_id=room, ts=MONDAY + 3660,
                text="yes count me in for saturday")
    for week in range(40):
        for i in range(3):
            add_message(conn, sender=BOB, chat_kind="group", chat_id=room,
                        ts=MONDAY + week * WEEK + 3 * 86_400 + i * 60,
                        text=f"group chat about {TOPICS[week % 8]} {week} {i}")
        add_message(conn, from_me=1, chat_kind="group", chat_id=room,
                    ts=MONDAY + week * WEEK + 3 * 86_400 + 300, text=f"sounds good {week}")
    resolve(conn)
    build_series(conn)
    build_shapes(conn)
    places(conn, ada[100:102])
    build_windows(conn)
    embed_windows(conn, FakeEmbedder())
    return conn
