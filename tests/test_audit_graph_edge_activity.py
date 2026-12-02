"""The timeline should light an edge only for activity that supports it."""

import pytest

from memgraph.graph.build import build_graph
from memgraph.visual.export import build
from tests.fixtures.memdb import add_chat, add_handle, add_message, memory_db
from tests.fixtures.story import ADA, BOB, ME, MONDAY, WEEK, places, resolve


@pytest.fixture
def timeline(tmp_path):
    conn = memory_db(tmp_path / "memory.db")
    for handle in (ADA, BOB, ME):
        add_handle(conn, handle, is_self=int(handle == ME))
    shared = add_chat(conn, [ADA, BOB])
    ada_room = add_chat(conn, [ADA])
    bob_room = add_chat(conn, [BOB])
    ada_first = add_message(conn, sender=ADA, chat_kind="group", chat_id=shared, ts=MONDAY)
    add_message(conn, sender=BOB, chat_kind="group", chat_id=shared, ts=MONDAY + 60)
    add_message(conn, sender=ADA, chat_kind="group", chat_id=ada_room, ts=MONDAY + 12 * WEEK)
    bob_later = add_message(
        conn, sender=BOB, chat_kind="group", chat_id=bob_room, ts=MONDAY + 12 * WEEK,
    )
    resolve(conn)
    places(conn, [ada_first, bob_later])
    build_graph(conn)
    result = build(conn)
    conn.close()
    return result


def test_posts_in_separate_rooms_do_not_relight_the_shared_room_edge(timeline):
    edge, = [edge for edge in timeline["edges"] if edge["kind"] == "co_present"]

    assert edge["activity"][0] > 0
    assert edge["activity"][12] == 0


def test_a_new_mention_relights_only_its_authors_place_edge(timeline):
    edges = [edge for edge in timeline["edges"] if edge["kind"] == "mentions"]

    assert len(edges) == 2
    assert sum(edge["activity"][12] > 0 for edge in edges) == 1
