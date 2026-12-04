"""M3.1: nodes, evidence-bearing edges, and the absences the graph must state."""

import json
import sqlite3

import pytest

from conscience.graph.build import build_graph, sample
from conscience.resolve.contacts import load_contacts
from conscience.resolve.handles import resolve_handles
from conscience.resolve.people import build_people
from tests.fixtures.memdb import T0, add_chat, add_handle, add_lost_sent, add_message, memory_db

ADA, BOB, CARL = "+16135550123", "+16135550124", "+16135550125"
ME = "+16135550199"


@pytest.fixture
def mem(tmp_path):
    conn = memory_db(tmp_path / "memory.db")
    add_handle(conn, ME, is_self=1)
    return conn


def resolve(conn):
    resolve_handles(conn, default_region="CA")
    load_contacts(conn, [], region="CA")
    build_people(conn)


def build(conn):
    resolve(conn)
    return build_graph(conn)


def node_of(conn, raw):
    row = conn.execute(
        "SELECT n.id FROM nodes n JOIN person_handles ph ON ph.person_id = n.person_id"
        " WHERE ph.key = ?", (f"tel:{raw}",)).fetchone()
    return row[0] if row else None


def edges(conn, type_=None):
    sql = "SELECT source_id, target_id, type, weight, evidence, evidence_count FROM edges"
    if type_:
        sql += f" WHERE type = '{type_}'"
    return [dict(zip(("source", "target", "type", "weight", "evidence", "count"), r))
            for r in conn.execute(sql)]


# --- the sample is the evidence, so it must be predictable ----------------------

def test_a_short_relationship_keeps_every_message():
    assert sample([1, 2, 3], n=20) == [1, 2, 3]


def test_a_long_one_keeps_the_ends_and_a_spread_between():
    picked = sample(list(range(1, 101)), n=5)
    assert len(picked) == 5
    assert (picked[0], picked[-1]) == (1, 100), "the start and end of a relationship"
    assert picked == sorted(set(picked))
    gaps = [b - a for a, b in zip(picked, picked[1:])]
    assert max(gaps) - min(gaps) <= 1, "evenly spread, not clustered"


def test_the_same_messages_always_give_the_same_evidence():
    assert sample(list(range(500)), n=7) == sample(list(range(500)), n=7)


# --- nodes ---------------------------------------------------------------------

def test_every_real_person_becomes_a_node(mem):
    add_handle(mem, ADA)
    add_handle(mem, BOB)
    build(mem)
    assert mem.execute("SELECT count(*) FROM nodes WHERE kind = 'person'").fetchone()[0] == 3


def test_organizations_are_not_in_the_graph(mem):
    """M2.5 keeps services out of relationships; the graph inherits that."""
    add_handle(mem, ADA)
    add_handle(mem, "262966")
    add_message(mem, sender="262966", counterpart="262966")
    build(mem)
    labels = [r[0] for r in mem.execute("SELECT label FROM nodes")]
    assert "shortcode:262966" not in labels and "262966" not in labels


def test_two_people_sharing_a_name_stay_two_nodes(mem, tmp_path):
    """Names are not identity — the unique index is on the person, not the label."""
    add_handle(mem, ADA)
    add_handle(mem, BOB)
    mem.execute("UPDATE handles SET region = 'CA'")
    resolve(mem)
    mem.execute("UPDATE persons SET name = 'Alex Kim' WHERE is_self = 0")
    build_graph(mem)
    assert mem.execute("SELECT count(*) FROM nodes WHERE label = 'Alex Kim'").fetchone()[0] == 2


# --- messaged edges ------------------------------------------------------------

def test_direct_messages_become_an_edge_each_way(mem):
    add_handle(mem, ADA)
    add_message(mem, sender=ADA, counterpart=ADA, ts=T0)
    add_message(mem, sender=ADA, counterpart=ADA, ts=T0 + 60)
    add_message(mem, counterpart=ADA, from_me=1, ts=T0 + 120)
    build(mem)
    me, ada = node_of(mem, ME), node_of(mem, ADA)
    by_pair = {(e["source"], e["target"]): e for e in edges(mem, "messaged")}
    assert by_pair[(ada, me)]["weight"] == 2
    assert by_pair[(me, ada)]["weight"] == 1


def test_an_edge_names_the_messages_behind_it(mem):
    add_handle(mem, ADA)
    ids = [add_message(mem, sender=ADA, counterpart=ADA, ts=T0 + i) for i in range(3)]
    build(mem)
    edge = edges(mem, "messaged")[0]
    assert json.loads(edge["evidence"]) == ids and edge["count"] == 3


def test_evidence_is_capped_but_the_count_is_not(mem):
    add_handle(mem, ADA)
    for i in range(200):
        add_message(mem, sender=ADA, counterpart=ADA, ts=T0 + i)
    build(mem)
    edge = edges(mem, "messaged")[0]
    assert edge["count"] == 200 and len(json.loads(edge["evidence"])) == 20


def test_a_group_message_you_sent_is_not_a_message_to_anyone(mem):
    """The trap M2 exposed: it would invent a reply to every member."""
    add_handle(mem, ADA)
    add_handle(mem, BOB)
    chat = add_chat(mem, [ADA, BOB])
    add_message(mem, chat_kind="group", chat_id=chat, from_me=1)
    add_message(mem, sender=ADA, chat_kind="group", chat_id=chat)
    build(mem)
    assert edges(mem, "messaged") == []


def test_edge_weights_are_the_direct_counts_m2_recorded(mem):
    """The graph may not invent traffic M2 did not count."""
    add_handle(mem, ADA)
    add_handle(mem, BOB)
    for i in range(4):
        add_message(mem, sender=ADA, counterpart=ADA, ts=T0 + i)
    add_message(mem, counterpart=ADA, from_me=1, ts=T0 + 10)
    add_message(mem, sender=BOB, counterpart=BOB, ts=T0 + 20)
    build(mem)

    for person_id, received, sent in mem.execute(
        "SELECT pr.person_id, pr.direct_received, pr.direct_sent FROM person_reciprocity pr"
        " JOIN persons p ON p.id = pr.person_id WHERE p.is_self = 0"
    ):
        node = mem.execute("SELECT id FROM nodes WHERE person_id = ?", (person_id,)).fetchone()
        if node is None:
            continue   # an organization: not in the graph at all
        # They are the source of what they wrote, the target of what you wrote.
        assert weight_between(mem, node[0], node_of(mem, ME)) == received
        assert weight_between(mem, node_of(mem, ME), node[0]) == sent


def weight_between(conn, source, target):
    row = conn.execute(
        "SELECT weight FROM edges WHERE type = 'messaged' AND source_id = ? AND target_id = ?",
        (source, target)).fetchone()
    return row[0] if row else 0


# --- co-presence ---------------------------------------------------------------

def test_two_people_in_one_group_are_co_present_not_correspondents(mem):
    add_handle(mem, ADA)
    add_handle(mem, BOB)
    chat = add_chat(mem, [ADA, BOB])
    add_message(mem, sender=ADA, chat_kind="group", chat_id=chat, ts=T0)
    add_message(mem, sender=BOB, chat_kind="group", chat_id=chat, ts=T0 + 60)
    build(mem)
    assert len(edges(mem, "co_present")) == 1
    assert edges(mem, "messaged") == []


def test_co_presence_is_stored_once(mem):
    add_handle(mem, ADA)
    add_handle(mem, BOB)
    for chat in (add_chat(mem, [ADA, BOB]), add_chat(mem, [ADA, BOB])):
        add_message(mem, sender=ADA, chat_kind="group", chat_id=chat)
        add_message(mem, sender=BOB, chat_kind="group", chat_id=chat)
    build(mem)
    pairs = {(e["source"], e["target"]) for e in edges(mem, "co_present")}
    assert len(pairs) == 1
    source, target = next(iter(pairs))
    assert source < target, "an undirected edge stored both ways is counted twice"


def test_someone_who_never_posted_is_not_co_present(mem):
    """Membership is not presence: evidence has to be a message."""
    add_handle(mem, ADA)
    add_handle(mem, BOB)
    chat = add_chat(mem, [ADA, BOB])
    add_message(mem, sender=ADA, chat_kind="group", chat_id=chat)
    build(mem)
    assert edges(mem, "co_present") == []


def test_you_are_co_present_in_your_own_groups(mem):
    add_handle(mem, ADA)
    chat = add_chat(mem, [ADA])
    add_message(mem, sender=ADA, chat_kind="group", chat_id=chat, ts=T0)
    add_message(mem, chat_kind="group", chat_id=chat, from_me=1, ts=T0 + 60)
    build(mem)
    pair = edges(mem, "co_present")[0]
    assert {pair["source"], pair["target"]} == {node_of(mem, ME), node_of(mem, ADA)}


# --- mentions ------------------------------------------------------------------

def place(conn, name):
    row = conn.execute("SELECT id FROM nodes WHERE kind = 'place' AND label = ?",
                       (name,)).fetchone()
    return row[0] if row else None


def extracted(conn, name, message_ids):
    """Stand in for M3.2's output: a kept place and the messages naming it.

    Written after `resolve`, never before — re-resolving drops extracted places,
    because they quote message ids and are filtered against contact names.
    """
    from conscience.graph.ner import SCHEMA as PLACE_SCHEMA

    if "place_candidates" not in tables(conn):
        for stmt in PLACE_SCHEMA:
            conn.execute(stmt)
    n = len(message_ids)
    conn.execute(
        "INSERT OR IGNORE INTO place_candidates (name, label, mentions, messages, people,"
        " capitalized, prepositional, occurrences, first_ts, last_ts, kept, rejected_for)"
        " VALUES (?, 'GPE', ?, ?, 1, ?, ?, 0, ?, ?, 1, NULL)",
        (name, n, n, n, n, T0, T0 + n * 60))
    conn.executemany("INSERT OR IGNORE INTO place_mentions (name, message_id) VALUES (?, ?)",
                     [(name, i) for i in message_ids])


def said(conn, raw, n, text="heading to Toronto later", *, from_me=0):
    return [add_message(conn, sender=None if from_me else raw, counterpart=raw,
                        from_me=from_me, ts=T0 + i * 60, text=text) for i in range(n)]


def test_a_place_someone_named_becomes_a_node_with_an_edge_from_them(mem):
    add_handle(mem, ADA)
    ids = said(mem, ADA, 3)
    resolve(mem)
    extracted(mem, "toronto", ids)
    report = build_graph(mem)

    assert report["place_nodes"] == 1 and report["mentions"] == 1
    edge = edges(mem, "mentions")[0]
    assert (edge["source"], edge["target"]) == (node_of(mem, ADA), place(mem, "toronto"))
    assert json.loads(edge["evidence"]) == ids and edge["count"] == 3


def test_a_mention_belongs_to_whoever_wrote_it_not_whoever_read_it(mem):
    """`person_messages` names the recipient of a message you sent. A mention
    is the writer's, or every place you named becomes one they named."""
    add_handle(mem, ADA)
    ids = said(mem, ADA, 3, from_me=1)
    resolve(mem)
    extracted(mem, "toronto", ids)
    build_graph(mem)

    edge = edges(mem, "mentions")[0]
    assert edge["source"] == node_of(mem, ME), "you wrote it"
    assert edge["source"] != node_of(mem, ADA)


def test_two_people_naming_one_place_share_the_node(mem):
    add_handle(mem, ADA)
    add_handle(mem, BOB)
    ids = said(mem, ADA, 3) + said(mem, BOB, 3)
    resolve(mem)
    extracted(mem, "toronto", ids)
    report = build_graph(mem)
    assert report["place_nodes"] == 1 and report["mentions"] == 2


def test_a_rejected_place_never_reaches_the_graph(mem):
    add_handle(mem, ADA)
    ids = said(mem, ADA, 3)
    resolve(mem)
    extracted(mem, "toronto", ids)
    mem.execute("UPDATE place_candidates SET kept = 0, rejected_for = 'too_rare'")
    assert build_graph(mem)["place_nodes"] == 0


def test_every_place_node_is_reachable_from_a_message(mem):
    """The milestone's bar, enforced by construction: a place nobody in the
    graph can be shown to have named is a claim with no evidence behind it."""
    add_handle(mem, ADA)
    add_handle(mem, "262966")
    mine = said(mem, ADA, 3)
    theirs = [add_message(mem, sender="262966", counterpart="262966", ts=T0 + 9000 + i,
                          text="your parcel reached Ottawa") for i in range(3)]
    resolve(mem)
    extracted(mem, "toronto", mine)
    extracted(mem, "ottawa", theirs)
    build_graph(mem)

    assert place(mem, "ottawa") is None, "organizations are not in the graph (M2.5)"
    for node_id, in mem.execute("SELECT id FROM nodes WHERE kind = 'place'"):
        assert mem.execute("SELECT count(*) FROM edges WHERE target_id = ?",
                           (node_id,)).fetchone()[0] > 0


def test_a_graph_built_before_any_extraction_simply_has_no_places(mem):
    add_handle(mem, ADA)
    add_message(mem, sender=ADA, counterpart=ADA)
    report = build(mem)
    assert report["place_nodes"] == 0 and report["mentions"] == 0


# --- gaps ----------------------------------------------------------------------

def test_a_lost_sent_side_is_recorded_as_a_gap_not_a_missing_edge(mem):
    add_handle(mem, ADA)
    for i in range(5):
        add_message(mem, sender=ADA, counterpart=ADA, ts=T0 + i * 60)
    lost = add_lost_sent(mem, ts=T0 + 30)
    report = build(mem)

    assert report["gaps"] == 1
    node_id, kind, evidence = mem.execute(
        "SELECT node_id, kind, evidence FROM graph_gaps").fetchone()
    assert node_id == node_of(mem, ADA) and kind == "sent_side_lost"
    assert json.loads(evidence) == [lost]
    assert not any(e["source"] == node_of(mem, ME) for e in edges(mem, "messaged"))


def test_a_two_way_conversation_records_no_gap(mem):
    add_handle(mem, ADA)
    add_message(mem, sender=ADA, counterpart=ADA, ts=T0)
    add_message(mem, counterpart=ADA, from_me=1, ts=T0 + 60)
    add_lost_sent(mem, ts=T0 + 120)
    assert build(mem)["gaps"] == 0


# --- the constraints the database enforces itself ------------------------------

def test_an_edge_without_evidence_is_refused(mem):
    add_handle(mem, ADA)
    build(mem)
    me, ada = node_of(mem, ME), node_of(mem, ADA)
    with pytest.raises(sqlite3.IntegrityError, match="json_array_length"):
        mem.execute("INSERT INTO edges (source_id, target_id, type, weight, first_ts, last_ts,"
                    " evidence, evidence_count) VALUES (?, ?, 'messaged', 1, 0, 0, '[]', 1)",
                    (me, ada))


def test_an_edge_to_nowhere_is_refused(mem):
    add_handle(mem, ADA)
    build(mem)
    mem.execute("PRAGMA foreign_keys = ON")
    with pytest.raises(sqlite3.IntegrityError):
        mem.execute("INSERT INTO edges (source_id, target_id, type, weight, first_ts, last_ts,"
                    " evidence, evidence_count) VALUES (?, 99999, 'mentions', 1, 0, 0, '[1]', 1)",
                    (node_of(mem, ADA),))


# --- the teardown list, which has now gone stale three times ------------------

def test_every_derived_table_is_also_torn_down():
    """M1 and M2 drop everything above them by name. A table added to a layer's
    schema and not to that list breaks both of them with a foreign key error,
    which is how this went wrong four times — once per table added, and once
    more when this guard listed its schemas by hand and a new module was not
    among them. It now finds every SCHEMA in the derived layers itself — every
    package but the three underneath, so a new layer (M6's, say) is covered
    the day it is created, not the day someone remembers to list it.
    """
    import importlib
    import pkgutil
    import re

    import conscience
    from conscience.derived import DERIVED_OBJECTS

    underneath = {"sources", "ingest", "resolve"}   # the layers that do the tearing down
    statements = []
    for layer in pkgutil.iter_modules(conscience.__path__):
        if not layer.ispkg or layer.name in underneath:
            continue
        package = importlib.import_module(f"conscience.{layer.name}")
        for info in pkgutil.iter_modules(package.__path__):
            # "export 2.py" is a sync tool's copy, not a module: no import
            # statement can name it, so nothing in conscience runs it.
            if not info.name.isidentifier():
                continue
            module = importlib.import_module(f"{package.__name__}.{info.name}")
            statements += getattr(module, "SCHEMA", [])
    assert statements, "found no schemas at all — the discovery is broken, not the list"
    # "IF NOT EXISTS" is not a table: a layer that keeps its tables across runs
    # (M6's narrations) must still be torn down when M1 or M2 is rebuilt.
    created = {m.group(2) for stmt in statements
               for m in [re.match(r"\s*CREATE (TABLE|VIEW)\s+(?:IF NOT EXISTS\s+)?(\w+)", stmt)]
               if m}
    missing = created - {name for _, name in DERIVED_OBJECTS}
    assert not missing, f"not in conscience.derived.DERIVED_OBJECTS: {sorted(missing)}"


def test_the_whole_chain_runs_in_order_and_again(tmp_path):
    """Ingest, resolve, graph — then ingest again with a graph already there."""
    from conscience.db import open_memory, open_snapshot
    from conscience.ingest.pipeline import ingest
    from conscience.sources.imessage import STYLE_DIRECT, IMessageSource
    from conscience.demo.chatdb import ChatDB, ns

    db = ChatDB(tmp_path / "chat.db")
    db.handle(1, "+16135550123")
    db.chat(10, STYLE_DIRECT, [1])
    for i in range(3):
        db.message(chat=10, date=ns(T0 + i), handle=1, text="see you in Toronto")
    path = db.done()
    mem = open_memory(tmp_path / "memory.db")

    for run in range(2):
        ingest(IMessageSource(open_snapshot(path)), mem)
        resolve(mem)
        report = build_graph(mem)
        assert report["person_nodes"] >= 1, f"run {run}"


# --- rebuilding ----------------------------------------------------------------

def test_rebuilding_replaces_the_graph_rather_than_adding_to_it(mem):
    add_handle(mem, ADA)
    add_message(mem, sender=ADA, counterpart=ADA)
    first = build(mem)
    second = build_graph(mem)
    assert first["edges"] == second["edges"]
    assert mem.execute("SELECT count(*) FROM nodes").fetchone()[0] == second["nodes"]


def test_resolving_again_is_not_blocked_by_the_graph(mem):
    """The graph holds a foreign key into `persons`. Without a teardown order,
    every M2 step fails outright once a graph exists."""
    add_handle(mem, ADA)
    add_message(mem, sender=ADA, counterpart=ADA)
    build(mem)
    resolve(mem)   # must not raise FOREIGN KEY constraint failed
    assert tables(mem) & {"nodes", "edges", "graph_gaps"} == set()


def test_rebuilding_the_people_takes_the_extracted_places_too(mem):
    """Places quote message ids and are filtered against your contact names.
    A re-resolve changes the second, a re-ingest changes the first."""
    from conscience.graph.ner import SCHEMA as PLACE_SCHEMA

    add_handle(mem, ADA)
    add_message(mem, sender=ADA, counterpart=ADA)
    build(mem)
    for stmt in PLACE_SCHEMA:
        mem.execute(stmt)
    assert "place_candidates" in tables(mem)
    resolve(mem)
    assert "place_candidates" not in tables(mem)


def test_re_ingesting_is_not_blocked_by_the_graph(mem, tmp_path):
    """Message ids are handed out afresh by ingest, so stored evidence would
    point at whatever message inherited the number."""
    from conscience.ingest.pipeline import SCHEMA

    add_handle(mem, ADA)
    add_message(mem, sender=ADA, counterpart=ADA)
    build(mem)
    for stmt in SCHEMA:
        mem.execute(stmt)   # must not raise
    assert tables(mem) & {"nodes", "edges", "graph_gaps", "place_candidates"} == set()


def tables(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_a_failed_build_leaves_the_previous_graph_alone(mem):
    add_handle(mem, ADA)
    add_message(mem, sender=ADA, counterpart=ADA)
    build(mem)
    before = mem.execute("SELECT count(*) FROM edges").fetchone()[0]
    mem.execute("DROP TABLE person_reciprocity")
    with pytest.raises(sqlite3.OperationalError):
        build_graph(mem)
    assert mem.execute("SELECT count(*) FROM edges").fetchone()[0] == before
