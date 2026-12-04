"""The timeline should light an edge only for activity that supports it."""

import pytest

from conscience.graph.build import build_graph
from conscience.graph.schema import EVIDENCE_SAMPLE
from conscience.visual.export import activity, build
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


# --- beyond the reported cases ----------------------------------------------

def _timeline(tmp_path, rooms, posts, *, mentioned=()):
    """posts: (room index, sender or ME, week); mentioned: indexes into posts."""
    conn = memory_db(tmp_path / "memory.db")
    for handle in (ADA, BOB, ME):
        add_handle(conn, handle, is_self=int(handle == ME))
    chats = [add_chat(conn, members) for members in rooms]
    ids = [add_message(conn, sender=None if who == ME else who, from_me=int(who == ME),
                       chat_kind="group", chat_id=chats[room], ts=MONDAY + week * WEEK + i)
           for i, (room, who, week) in enumerate(posts)]
    resolve(conn)
    if mentioned:
        places(conn, [ids[i] for i in mentioned])
    build_graph(conn)
    result = build(conn)
    names = {n["id"]: n["label"] for n in result["nodes"]}
    conn.close()
    return {(kind, *sorted(names[e[s]] for s in ("source", "target"))): e["activity"]
            for e in result["edges"] for kind in [e["kind"]]}, names


def test_each_posting_in_a_different_shared_room_does_not_light_the_pair(tmp_path):
    """Both rooms are shared, but in week 12 they are in different ones."""
    edges, _ = _timeline(tmp_path, [[ADA, BOB], [ADA, BOB]], [
        (0, ADA, 0), (0, BOB, 0), (1, ADA, 0), (1, BOB, 0),
        (0, ADA, 12), (1, BOB, 12)])
    edge = edges["co_present", *sorted(_names(edges, "co_present"))]
    assert edge[0] > 0 and edge[12] == 0


def test_both_posting_in_the_same_shared_room_lights_the_pair(tmp_path):
    edges, _ = _timeline(tmp_path, [[ADA, BOB], [ADA, BOB]], [
        (0, ADA, 0), (0, BOB, 0), (1, ADA, 0), (1, BOB, 0),
        (1, ADA, 12), (1, BOB, 12)])
    edge = edges["co_present", *sorted(_names(edges, "co_present"))]
    assert edge[12] == 0.125


def test_your_room_edge_follows_the_others_posts_in_that_room_only(tmp_path):
    """You read every room you are in, so your side never dims the line — but
    their posts in a room you are not in do not light it."""
    edges, names = _timeline(tmp_path, [[ADA, ME], [ADA, BOB]], [
        (0, ADA, 0), (0, ME, 0), (1, ADA, 0), (1, BOB, 0),
        (0, ADA, 10), (1, ADA, 20)])
    ada = next(label for label in names.values() if label not in ("You",) and
               ("co_present", *sorted(["You", label])) in edges)
    mine = edges["co_present", *sorted(["You", ada])]
    assert mine[10] > 0                    # Ada posted in your room; you had not for weeks
    assert mine[20] == 0                   # Ada posted only in a room you are not in


def test_your_own_mentions_light_your_place_edge(tmp_path):
    edges, _ = _timeline(tmp_path, [[ADA, ME]], [
        (0, ADA, 0), (0, ME, 0), (0, ME, 12)], mentioned=[0, 2])
    mentions = {key: act for key, act in edges.items() if key[0] == "mentions"}
    yours = [act for key, act in mentions.items() if "You" in key]
    theirs = [act for key, act in mentions.items() if "You" not in key]
    assert len(yours) == len(theirs) == 1
    assert yours[0][0] == 0 and yours[0][12] > 0
    assert theirs[0][0] > 0 and theirs[0][12] == 0


def test_every_week_counts_not_only_the_evidence_sample(tmp_path):
    """More posts than the edge keeps as evidence: every week still lights."""
    weeks = 3 * EVIDENCE_SAMPLE
    edges, _ = _timeline(tmp_path, [[ADA, BOB]], [
        (0, who, week) for week in range(weeks) for who in (ADA, BOB)], mentioned=range(0, 2 * weeks, 2))
    co_present = edges["co_present", *sorted(_names(edges, "co_present"))]
    mention, = [act for key, act in edges.items() if key[0] == "mentions"]
    expected = activity([1] * weeks)
    assert co_present == expected
    assert mention == expected


def _names(edges, kind):
    (key,) = [key for key in edges if key[0] == kind]
    return key[1:]
