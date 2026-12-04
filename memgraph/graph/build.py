"""M3.1: build the graph from resolved people and their messages.

Only two kinds of edge need no language model, and they are the two that carry
the most weight in a relationship graph:

  messaged    a direct message from one person to another. Direct chats have
              exactly one recipient, so these are the only messages whose
              direction is a fact rather than an inference.
  co_present  both posted in the same group chat. This is not a conversation
              and is deliberately a different type: treating it as one turns
              every acquaintance in a busy group into a close correspondent.

Nothing here counts a group message you sent as a message to any one person,
and nothing infers a missing direction. Where M2 recorded that your side of a
relationship was lost, this writes a gap rather than an edge, so the absence is
a stated fact instead of a silence that reads like indifference.
"""

import json
import sqlite3
from collections import Counter, defaultdict

from memgraph.graph import drop_graph
from memgraph.graph.schema import EVIDENCE_SAMPLE, SCHEMA
from memgraph.resolve.people import PERSON, UNATTRIBUTED_WINDOW


def sample(ids: list[int], n: int = EVIDENCE_SAMPLE) -> list[int]:
    """A fixed, evenly spread subset — the ends and the middle, never random.

    Given in the order passed in, which callers keep chronological: the point
    of the sample is to let a reader check the beginning, middle and end of a
    relationship rather than whichever messages happened to sort first.
    """
    if len(ids) <= n:
        return list(ids)
    step = (len(ids) - 1) / (n - 1)
    return [ids[round(i * step)] for i in range(n)]


def _person_nodes(conn: sqlite3.Connection) -> dict[int, int]:
    """One node per real person. Organizations are not relationships (M2.5)."""
    nodes = {}
    for person_id, name, is_self, key in conn.execute(
        "SELECT p.id, p.name, p.is_self, min(ph.key) FROM persons p"
        " JOIN person_handles ph ON ph.person_id = p.id"
        f" WHERE p.kind = '{PERSON}' GROUP BY p.id ORDER BY p.id"
    ):
        cur = conn.execute(
            "INSERT INTO nodes (kind, person_id, label, is_self) VALUES ('person', ?, ?, ?)",
            (person_id, name or key, is_self))
        nodes[person_id] = cur.lastrowid
    return nodes


def _self_node(conn: sqlite3.Connection, nodes: dict[int, int]) -> int | None:
    """The owner's node, if the source ever said which handles are theirs."""
    row = conn.execute("SELECT id FROM persons WHERE is_self = 1").fetchone()
    return nodes.get(row[0]) if row else None


def _messaged_edges(conn: sqlite3.Connection, nodes: dict[int, int],
                    self_node: int | None) -> int:
    """Direct messages, in the direction the source actually recorded."""
    if self_node is None:
        return 0
    sent: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
    for person_id, message_id, ts, is_from_me in conn.execute(
        "SELECT person_id, message_id, ts_unix, is_from_me FROM person_messages"
        " WHERE chat_kind = 'direct' ORDER BY ts_unix, message_id"
    ):
        if person_id not in nodes or nodes[person_id] == self_node:
            continue
        pair = ((self_node, nodes[person_id]) if is_from_me
                else (nodes[person_id], self_node))
        sent[pair].append((message_id, ts))
    for (source, target), rows in sent.items():
        _write_edge(conn, source, target, "messaged", rows)
    return len(sent)


def group_posts(conn: sqlite3.Connection, nodes: dict[int, int],
                self_node: int | None) -> dict[int, dict[int, list[tuple[int, int]]]]:
    """{chat_id: {node: [(message_id, ts), …]}}: who posted in each group chat.

    Co-presence is built from this, and the timeline lights its edges from it,
    so the two cannot disagree about which posts support a pair.
    """
    posts: dict[int, dict[int, list[tuple[int, int]]]] = defaultdict(lambda: defaultdict(list))
    for chat_id, person_id, message_id, ts in conn.execute(
        "SELECT m.chat_id, pm.person_id, pm.message_id, pm.ts_unix"
        " FROM person_messages pm JOIN messages m ON m.id = pm.message_id"
        " WHERE pm.chat_kind = 'group' AND m.chat_id IS NOT NULL"
        " ORDER BY pm.ts_unix, pm.message_id"
    ):
        if person_id in nodes:
            posts[chat_id][nodes[person_id]].append((message_id, ts))
    # Your own group messages name no recipient, so M2 attributes them to
    # nobody — but you were plainly in the room.
    if self_node is not None:
        for chat_id, message_id, ts in conn.execute(
            "SELECT chat_id, id, ts_unix FROM messages"
            " WHERE chat_kind = 'group' AND is_from_me = 1 AND chat_id IS NOT NULL"
            " ORDER BY ts_unix, id"
        ):
            posts[chat_id][self_node].append((message_id, ts))
    return posts


def _co_present_edges(conn: sqlite3.Connection, nodes: dict[int, int],
                      self_node: int | None) -> int:
    """Two people who both posted in one group chat, weighted by that chat."""
    pairs: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
    witnesses: dict[tuple[int, int], list[int]] = {}
    for by_node in group_posts(conn, nodes, self_node).values():
        present = sorted(by_node)
        for i, a in enumerate(present):
            for b in present[i + 1:]:
                pairs[(a, b)].extend(by_node[a] + by_node[b])
                witnesses.setdefault((a, b), [by_node[a][0][0], by_node[b][0][0]])
    for (source, target), rows in pairs.items():
        _write_edge(conn, source, target, "co_present", sorted(rows, key=lambda r: (r[1], r[0])),
                    witnesses=witnesses[(source, target)])
    return len(pairs)


def _write_edge(conn: sqlite3.Connection, source: int, target: int, type_: str,
                rows: list[tuple[int, int]], *, witnesses: list[int] = ()) -> None:
    ids = [message_id for message_id, _ in rows]
    stamps = [ts for _, ts in rows]
    evidence = ids
    if len(ids) > EVIDENCE_SAMPLE:
        kept = set(witnesses) | set(sample(ids, EVIDENCE_SAMPLE - len(witnesses)))
        evidence = [mid for mid in ids if mid in kept]
    conn.execute(
        "INSERT INTO edges (source_id, target_id, type, weight, first_ts, last_ts,"
        " evidence, evidence_count) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (source, target, type_, len(ids), min(stamps), max(stamps),
         json.dumps(evidence), len(ids)))


def _authors(conn: sqlite3.Connection, self_person: int | None) -> dict[int, int]:
    """Who wrote each message.

    Not the same question as who a message is *with*, which is what
    `person_messages` answers: for a message you sent, that view names the
    recipient. A mention belongs to whoever typed it.
    """
    authors = {}   # a lookup, so the order rows arrive in does not matter
    for message_id, is_from_me, person_id in conn.execute(
        "SELECT m.id, m.is_from_me, ph.person_id FROM messages m"
        " LEFT JOIN handles h ON h.source = m.source AND h.raw = m.sender"
        " LEFT JOIN handle_keys k ON k.handle_id = h.id"
        " LEFT JOIN person_handles ph ON ph.key = k.key"
    ):
        who = self_person if is_from_me else person_id
        if who is not None:
            authors[message_id] = who
    return authors


def mentions_by_author(conn: sqlite3.Connection, nodes: dict[int, int],
                       self_person: int | None) -> dict[tuple[str, int], list[tuple[int, int]]]:
    """{(place, person node): [(message_id, ts), …]}: each kept place, by who named it.

    `mentions` edges are built from this, and the timeline lights them from it.
    """
    by_pair: dict[tuple[str, int], list[tuple[int, int]]] = defaultdict(list)
    if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'place_mentions'").fetchone():
        return by_pair
    authors = _authors(conn, self_person)
    for name, message_id, ts in conn.execute(
        "SELECT pm.name, pm.message_id, m.ts_unix FROM place_mentions pm"
        " JOIN place_candidates pc ON pc.name = pm.name AND pc.kept = 1"
        " JOIN messages m ON m.id = pm.message_id ORDER BY m.ts_unix, m.id"
    ):
        person = authors.get(message_id)
        if person in nodes:
            by_pair[(name, nodes[person])].append((message_id, ts))
    return by_pair


def _place_nodes_and_mentions(conn: sqlite3.Connection, nodes: dict[int, int],
                              self_person: int | None) -> tuple[int, int]:
    """Places people named, and an edge from each person who named one.

    A place nobody in the graph can be shown to have mentioned gets no node:
    an unreachable node is a claim with no evidence behind it, which is the one
    thing this schema refuses.
    """
    by_pair = mentions_by_author(conn, nodes, self_person)
    place_nodes: dict[str, int] = {}
    for (name, person_node), rows in by_pair.items():
        if name not in place_nodes:
            cur = conn.execute(
                "INSERT INTO nodes (kind, label) VALUES ('place', ?)", (name,))
            place_nodes[name] = cur.lastrowid
        _write_edge(conn, person_node, place_nodes[name], "mentions", rows)
    return len(place_nodes), len(by_pair)


def _gaps(conn: sqlite3.Connection, nodes: dict[int, int]) -> int:
    """Where M2 found your side of a relationship missing, say so.

    Without this the graph would simply have no edge from you to them, which
    reads as "never replied" — the conclusion the data cannot support.
    """
    written = 0
    for person_id, received, lost in conn.execute(
        "SELECT person_id, direct_received, sent_unattributed FROM person_reciprocity"
        " WHERE sent_complete = 0 AND direct_received > 0 ORDER BY person_id"
    ):
        if person_id not in nodes:
            continue
        ids = [row[0] for row in conn.execute(
            "SELECT DISTINCT m.id FROM messages m"
            " JOIN ingest_misses im ON im.message_id = m.id AND im.reason = 'unknown_recipient'"
            " JOIN person_messages pm ON pm.person_id = ? AND pm.chat_kind = 'direct'"
            f" AND abs(m.ts_unix - pm.ts_unix) <= {UNATTRIBUTED_WINDOW}"
            " ORDER BY m.ts_unix, m.id", (person_id,))]
        if not ids:
            continue
        conn.execute(
            "INSERT INTO graph_gaps (node_id, kind, detail, evidence) VALUES (?, ?, ?, ?)",
            (nodes[person_id], "sent_side_lost",
             f"{received} message(s) in, none recorded back; {lost} message(s) you sent "
             "near this conversation lost their recipient in the source",
             json.dumps(sample(ids))))
        written += 1
    return written


def build_graph(conn: sqlite3.Connection, *, manage_transaction: bool = True) -> dict:
    """Rebuild nodes, edges and gaps from the resolved people."""
    counts: Counter = Counter()
    if manage_transaction:
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
    try:
        drop_graph(conn)
        for stmt in SCHEMA:
            conn.execute(stmt)
        nodes = _person_nodes(conn)
        self_node = _self_node(conn, nodes)
        counts["person_nodes"] = len(nodes)
        counts["messaged"] = _messaged_edges(conn, nodes, self_node)
        counts["co_present"] = _co_present_edges(conn, nodes, self_node)
        self_person = conn.execute("SELECT id FROM persons WHERE is_self = 1").fetchone()
        counts["place_nodes"], counts["mentions"] = _place_nodes_and_mentions(
            conn, nodes, self_person[0] if self_person else None)
        counts["gaps"] = _gaps(conn, nodes)
        report = _report(conn, counts)
        if manage_transaction:
            conn.execute("COMMIT")
    except BaseException:
        if manage_transaction:
            conn.execute("ROLLBACK")
        raise
    return report


def _report(conn: sqlite3.Connection, counts: Counter) -> dict:
    q = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "nodes": q("SELECT count(*) FROM nodes"),
        "person_nodes": counts["person_nodes"],
        "place_nodes": counts["place_nodes"],
        "edges": q("SELECT count(*) FROM edges"),
        "messaged": counts["messaged"],
        "co_present": counts["co_present"],
        "mentions": counts["mentions"],
        "mention_messages": q(
            "SELECT coalesce(sum(weight), 0) FROM edges WHERE type = 'mentions'"),
        "gaps": counts["gaps"],
        # Only `messaged` weights are message counts that can be added up. A
        # co-presence weight belongs to its pair: the same group message is
        # behind every pair in the room, so summing them counts it many times.
        "direct_messages": q("SELECT coalesce(sum(weight), 0) FROM edges WHERE type = 'messaged'"),
        "people_with_an_edge": q(
            "SELECT count(*) FROM nodes n WHERE n.kind = 'person' AND EXISTS"
            " (SELECT 1 FROM edges e WHERE e.source_id = n.id OR e.target_id = n.id)"),
        "isolated_people": q(
            "SELECT count(*) FROM nodes n WHERE n.kind = 'person' AND NOT EXISTS"
            " (SELECT 1 FROM edges e WHERE e.source_id = n.id OR e.target_id = n.id)"),
        # Contacts contributes people who never messaged at all. They are
        # real, they are just not evidence of anything yet.
        "silent_people": q(
            "SELECT count(*) FROM nodes n JOIN person_reciprocity pr ON pr.person_id = n.person_id"
            " WHERE n.kind = 'person' AND n.is_self = 0"
            " AND pr.direct_received + pr.direct_sent + pr.group_authored = 0"),
    }


def format_report(report: dict) -> str:
    return "\n".join([
        f"nodes                      {report['nodes']:>6,}"
        f"   ({report['person_nodes']:,} people, {report['place_nodes']:,} places)",
        f"edges                      {report['edges']:>6,}",
        f"  messaged                 {report['messaged']:>6,}"
        f"   ({report['direct_messages']:,} direct messages, both directions)",
        f"  co-present               {report['co_present']:>6,}"
        "   (pairs who both posted in one group chat)",
        f"  mentions                 {report['mentions']:>6,}"
        f"   ({report['mention_messages']:,} messages naming a place)",
        f"people with an edge        {report['people_with_an_edge']:>6,}",
        f"people with none           {report['isolated_people']:>6,}"
        f"   ({report['silent_people']:,} never wrote or received anything here;"
        " organizations are not in the graph at all)",
        f"recorded gaps              {report['gaps']:>6,}"
        "   (your side of the relationship was lost — not an absence of contact)",
    ])
