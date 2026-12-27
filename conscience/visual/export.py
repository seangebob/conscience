# M8: everything the page shows, as one JSON object. Holds message text and names: data folder only,
# never the repo.

import json
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone

from conscience.graph.build import group_posts, mentions_by_author
from conscience.graph.locate import AMBIGUOUS
from conscience.signal.frequency import WEEK, corpus_span

ACTIVE_WINDOW = 8        # weeks: long enough to bridge a quiet fortnight, short enough to fade


def activity(weekly: list[int], window: int = ACTIVE_WINDOW) -> list[float]:
    # Share of the last `window` weeks (this one included) with any message.
    out, active = [], 0
    for i, count in enumerate(weekly):
        active += count > 0
        if i >= window:
            active -= weekly[i - window] > 0
        out.append(round(active / window, 3))
    return out


def _weekly(rows, origin: int, weeks: int) -> dict:
    # {key: [messages in week 0, 1, …]} from (key, ts) rows.
    out = defaultdict(lambda: [0] * weeks)
    for key, ts in rows:
        week = (ts - origin) // WEEK
        if 0 <= week < weeks:
            out[key][week] += 1
    return out


def _edge_evidence(conn, node_activity: dict, place_labels: dict[int, str]):
    # Each edge's own posts. The edges table keeps only a sample, which misses weeks.
    persons = {person: node for node, (_, person, _) in node_activity.items()
               if node not in place_labels}
    self_node = next((node for node, (_, _, is_self) in node_activity.items() if is_self), None)
    self_person = node_activity[self_node][1] if self_node is not None else None
    rooms: dict = defaultdict(dict)
    for chat, by_node in group_posts(conn, persons, self_node).items():
        for node, rows in by_node.items():
            rooms[node][chat] = [ts for _, ts in rows]
    named = {key: [ts for _, ts in rows]
             for key, rows in mentions_by_author(conn, persons, self_person).items()}
    return rooms, named


def _week_counts(stamps: list[int], origin: int, weeks: int) -> list[int]:
    counts = [0] * weeks
    for ts in stamps:
        week = (ts - origin) // WEEK
        if 0 <= week < weeks:
            counts[week] += 1
    return counts


def _tables(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}


def _narrations(conn, tables: set[str]) -> dict:
    # {person_id: {chat_kind: [sentence, …]}} — each sentence with its citations.
    if "claims" not in tables:
        return {}
    from conscience.ground.evidence import claims

    verdicts = {}
    if "claim_checks" in tables:
        verdicts = {(p, k, i): v for p, k, i, v in conn.execute(
            "SELECT person_id, chat_kind, position, verdict FROM claim_checks")}
    # Each citation's message id, in claims() order, so the explorer can open it.
    ids = {(p, k, i): json.loads(raw) for p, k, i, raw in conn.execute(
        "SELECT person_id, chat_kind, position, cited_message_ids FROM claims")}
    out: dict = defaultdict(lambda: defaultdict(list))
    for c in claims(conn):
        where = (c.person_id, c.chat_kind, c.position)
        out[c.person_id][c.chat_kind].append({
            "text": c.text,
            "flagged": verdicts.get(where) == "unsupported",
            "cites": [{"n": m.number, "who": m.speaker, "day": m.day, "text": m.text, "id": mid}
                      for m, mid in zip(c.cited, ids[where])],
        })
    return out


def _positions(conn, tables: set[str]) -> dict[str, dict]:
    # {place: where it is, or the status that says why not}. A database from before the lookup has none.
    if "place_coords" not in tables:
        return {}
    fields = ("status", "lat", "lon", "kind", "country", "by", "described")
    # "London, Ontario, Canada": which London it is has to be readable, not only drawn.
    described = ("(SELECT o.described FROM place_options o WHERE o.place = c.place"
                 " AND o.geonameid = c.geonameid)" if "place_options" in tables else "NULL")
    return {place: dict(zip(fields, row)) for place, *row in conn.execute(
        f"SELECT place, status, lat, lon, kind, country, chosen_by, {described}"
        " FROM place_coords c")}


def _add_places(nodes: list[dict], edges: list[dict], positions: dict[str, dict]) -> None:
    # Where each place is, and who named it, most first. Being named is not proof anyone lives there.
    named_by = defaultdict(list)
    for e in edges:
        if e["kind"] == "mentions":
            for place, person in ((e["source"], e["target"]), (e["target"], e["source"])):
                named_by[place].append({"id": person, "count": e["weight"]})
    for node in nodes:
        if node["kind"] == "place":
            where = positions.get(node["label"])
            node["where"] = where
            node["unsure"] = where is not None and where["status"] == AMBIGUOUS
            node["named_by"] = sorted(named_by[node["id"]], key=lambda n: (-n["count"], n["id"]))


def build(conn: sqlite3.Connection) -> dict:
    span = corpus_span(conn)
    if span is None:                        # no messages yet: the same fields, nothing in them
        return {"weeks": 0, "origin": None, "start": None, "window": ACTIVE_WINDOW,
                "nodes": [], "edges": []}
    origin, last = span
    weeks = last + 1
    tables = _tables(conn)

    direct = _weekly(conn.execute(
        "SELECT person_id, ts_unix FROM person_messages WHERE chat_kind = 'direct'"), origin, weeks)
    group = _weekly(conn.execute(
        "SELECT person_id, ts_unix FROM person_messages WHERE chat_kind = 'group'"), origin, weeks)
    places = _weekly(conn.execute(
        # Every candidate's mentions; only kept places are nodes, so only theirs are drawn.
        "SELECT pm.name, m.ts_unix FROM place_mentions pm JOIN messages m ON m.id = pm.message_id")
        if "place_mentions" in tables else [], origin, weeks)
    shapes = defaultdict(dict)
    if "shapes" in tables:
        for p, kind, shape, why in conn.execute("SELECT person_id, chat_kind, shape, why FROM shapes"):
            shapes[p][kind] = {"shape": shape, "why": why}
    changes = defaultdict(list)
    if "changepoints" in tables:
        for p, chat, week, what in conn.execute(
                "SELECT person_id, chat_kind, week, kind FROM changepoints ORDER BY week"):
            changes[p].append({"chat": chat, "week": week, "type": what})   # type: start or stop
    told = _narrations(conn, tables)
    messages = {p: (d, g) for p, d, g in conn.execute(
        "SELECT person_id, sum(chat_kind = 'direct'), sum(chat_kind = 'group')"
        " FROM person_messages GROUP BY person_id")}
    zero = [0] * weeks
    always = [1.0] * weeks

    nodes, node_activity = [], {}
    for node_id, kind, person_id, label, is_self in conn.execute(
            "SELECT n.id, n.kind, n.person_id, coalesce(p.name, n.label), n.is_self FROM nodes n"
            " LEFT JOIN persons p ON p.id = n.person_id ORDER BY n.id"):
        if kind == "person":
            d, g = direct.get(person_id, zero), group.get(person_id, zero)
            act = always if is_self else [max(a, b) for a, b in
                                          zip(activity(d), activity(g))]
            d_total, g_total = messages.get(person_id, (0, 0))
            node = {"id": node_id, "kind": "self" if is_self else "person", "person": person_id,
                    "label": "You" if is_self else label, "messages": (d_total or 0) + (g_total or 0),
                    "direct": d if not is_self else [], "group": g if not is_self else [],
                    "shapes": shapes.get(person_id, {}), "changes": changes.get(person_id, []),
                    "narration": told.get(person_id, {})}
        else:
            weekly = places.get(label, zero)
            act = activity(weekly)
            node = {"id": node_id, "kind": kind, "label": label, "messages": sum(weekly),
                    "direct": weekly, "group": [], "shapes": {}, "changes": [], "narration": {}}
        node["activity"] = act
        node_activity[node_id] = (act, person_id, is_self)
        nodes.append(node)

    place_labels = {n["id"]: n["label"] for n in nodes if n["kind"] not in ("person", "self")}
    rooms, named = _edge_evidence(conn, node_activity, place_labels)
    room_activity: dict = {}

    def in_room(node: int, chat: int) -> list[float]:
        if (node, chat) not in room_activity:
            room_activity[node, chat] = activity(_week_counts(rooms[node][chat], origin, weeks))
        return room_activity[node, chat]

    edges, seen = [], {}
    for source, target, kind, weight in conn.execute(
            "SELECT source_id, target_id, type, weight FROM edges ORDER BY id"):
        key = (min(source, target), max(source, target), kind)
        if key in seen:                     # `messaged` exists once in each direction
            seen[key]["weight"] += weight
            continue
        a, b = node_activity.get(source), node_activity.get(target)
        if a is None or b is None:
            continue
        if kind == "messaged":
            other = b if a[2] else a
            act = activity(direct.get(other[1], zero))
        elif kind == "co_present":
            # Lit while both post in a room they share, not while each is busy elsewhere.
            pair = {source: a, target: b}
            act = [0.0] * weeks
            for chat in rooms.get(source, {}).keys() & rooms.get(target, {}).keys():
                sides = [in_room(n, chat) for n, info in pair.items() if not info[2]]
                act = [max(x, min(v)) for x, *v in zip(act, *sides)]
        else:                               # mentions: when this person named this place
            place, person = (target, source) if target in place_labels else (source, target)
            act = activity(_week_counts(named.get((place_labels[place], person), []),
                                        origin, weeks))
        edge = {"source": key[0], "target": key[1], "kind": kind, "weight": weight, "activity": act}
        seen[key] = edge
        edges.append(edge)
    _add_places(nodes, edges, _positions(conn, tables))

    start = datetime.fromtimestamp(origin, timezone.utc)
    return {"weeks": weeks, "origin": origin, "start": start.strftime("%Y-%m-%d"),
            "window": ACTIVE_WINDOW, "nodes": nodes, "edges": edges}


def counts(data: dict) -> dict:
    nodes = data["nodes"]
    return {"weeks": data["weeks"],
            "people": sum(n["kind"] == "person" for n in nodes),
            "places": sum(n["kind"] == "place" for n in nodes),
            "edges": len(data["edges"]),
            "narrated": sum(bool(n["narration"]) for n in nodes),
            "sentences": sum(len(s) for n in nodes for s in n["narration"].values()),
            "citations": sum(len(x["cites"]) for n in nodes for s in n["narration"].values()
                             for x in s)}
