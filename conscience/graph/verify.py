# M3.4: check the graph. A failed invariant is an error; a review is counted for the owner to judge.

import json
import sqlite3

from conscience.graph import gazetteer, locate
from conscience.resolve.verify import Finding, _q

WEAK_EVIDENCE = 1     # a place only one person ever named is thin
ISOLATED_SHARE = 0.5  # people with no edge at all, as a share of all people


def _has(conn: sqlite3.Connection, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone())


# --- invariants: these must hold -------------------------------------------------

def check_evidence_exists(conn) -> Finding:
    # An edge cites messages. Those messages have to be there.
    dangling = _q(conn, """SELECT count(*) FROM edges e
        JOIN json_each(e.evidence) j
        WHERE NOT EXISTS (SELECT 1 FROM messages m WHERE m.id = j.value)""")
    return Finding("every cited message exists", dangling == 0,
                   "all evidence resolves" if not dangling
                   else f"{dangling} citation(s) point at no message",
                   "Rebuild with `conscience graph`: a citation that resolves to nothing "
                   "is worse than no citation, because it reads as verified")


def check_nodes_have_people(conn) -> Finding:
    # A person node whose person was rebuilt is a node about nobody.
    orphans = _q(conn, "SELECT count(*) FROM nodes n WHERE n.person_id IS NOT NULL"
                       " AND NOT EXISTS (SELECT 1 FROM persons p WHERE p.id = n.person_id)")
    return Finding("every person node is a real person", orphans == 0,
                   "all person nodes mapped" if not orphans
                   else f"{orphans} node(s) point at a person who no longer exists")


def check_weights_match_m2(conn) -> Finding:
    # `messaged` weights match M2's message counts. Skipped when the source never says which handles
    # are the owner's.
    if not _q(conn, "SELECT count(*) FROM nodes WHERE is_self = 1"):
        return Finding("edge weights are M2's counts", False,
                       "no direction to check: the source never said which handles are yours",
                       "Not a fault — `messaged` edges need an owner to point at or away from. "
                       "Co-presence and mentions are unaffected",
                       advisory=True)
    mismatched = _q(conn, """SELECT count(*) FROM person_reciprocity pr
        JOIN nodes n ON n.person_id = pr.person_id AND n.is_self = 0
        WHERE pr.direct_received != coalesce(
                (SELECT weight FROM edges e WHERE e.type = 'messaged'
                  AND e.source_id = n.id AND e.target_id =
                      (SELECT id FROM nodes WHERE is_self = 1)), 0)
           OR pr.direct_sent != coalesce(
                (SELECT weight FROM edges e WHERE e.type = 'messaged'
                  AND e.target_id = n.id AND e.source_id =
                      (SELECT id FROM nodes WHERE is_self = 1)), 0)""")
    return Finding("edge weights are M2's counts", mismatched == 0,
                   "weights agree with person_reciprocity" if not mismatched
                   else f"{mismatched} person(s) whose edges disagree with M2",
                   "The graph may not invent traffic M2 did not count")


def check_places_are_reachable(conn) -> Finding:
    # A place nobody can be shown to have named is a claim with no evidence.
    stranded = _q(conn, "SELECT count(*) FROM nodes n WHERE n.kind = 'place'"
                        " AND NOT EXISTS (SELECT 1 FROM edges e WHERE e.target_id = n.id)")
    return Finding("every place was named by someone", stranded == 0,
                   "all places reachable" if not stranded
                   else f"{stranded} place(s) with no one behind them")


def check_places_have_a_position_or_a_reason(conn) -> Finding:
    # Every kept place is on the map or says why not, so none is silently left off.
    name = "every place has a position or a reason"
    if not _has(conn, "place_coords"):
        return Finding(name, False, "places not looked up yet",
                       f"Run `{locate.LOCATE}`", advisory=True)
    kept = ("SELECT name FROM place_candidates WHERE kept = 1" if _has(conn, "place_candidates")
            else "SELECT NULL AS name WHERE 0")
    wrong = _q(conn, f"""SELECT (SELECT count(*) FROM ({kept}) k WHERE NOT EXISTS
                                 (SELECT 1 FROM place_coords c WHERE c.place = k.name))
        + (SELECT count(*) FROM place_coords WHERE place NOT IN ({kept}))""")
    if wrong:
        return Finding(name, False, f"{wrong} place(s) missing, or no longer kept",
                       "Re-run `conscience graph`")
    waiting = _q(conn, f"SELECT count(*) FROM place_coords WHERE status = '{locate.NO_LIST}'")
    if waiting:
        return Finding(name, False, f"{waiting} place(s) waiting for the place list",
                       f"Run `{gazetteer.FETCH}` once, then `{locate.LOCATE}`", advisory=True)
    if locate.waiting(conn):
        return Finding(name, False, "looked up with an older place list, or before your last choice",
                       f"Run `{locate.LOCATE}`", advisory=True)
    total = _q(conn, "SELECT count(*) FROM place_coords")
    placed = _q(conn, f"SELECT count(*) FROM place_coords WHERE status = '{locate.PLACED}'")
    return Finding(name, True, f"{placed} of {total} on the map, the rest say why not")


def check_undirected_edges_are_single(conn) -> Finding:
    # Stored both ways, a co-presence pair counts twice everywhere.
    doubled = _q(conn, """SELECT count(*) FROM edges a JOIN edges b
        ON a.type = 'co_present' AND b.type = 'co_present'
        AND a.source_id = b.target_id AND a.target_id = b.source_id""")
    return Finding("co-presence is stored once", doubled == 0,
                   "no mirrored pairs" if not doubled else f"{doubled} pair(s) stored both ways")


def check_copresence_evidence_covers_both_people(conn) -> Finding:
    authors = {mid: (chat, person) for mid, chat, person in conn.execute("""
        SELECT m.id, m.chat_id, CASE WHEN m.is_from_me = 1
          THEN (SELECT id FROM persons WHERE is_self = 1) ELSE pm.person_id END
        FROM messages m LEFT JOIN person_messages pm ON pm.message_id = m.id
        WHERE m.chat_kind = 'group' AND m.chat_id IS NOT NULL""")}
    people = dict(conn.execute("SELECT id, person_id FROM nodes WHERE kind = 'person'"))
    broken = 0
    for source, target, raw in conn.execute(
            "SELECT source_id, target_id, evidence FROM edges WHERE type = 'co_present'"):
        rooms = {source: set(), target: set()}
        for mid in json.loads(raw):
            room, author = authors.get(mid, (None, None))
            for node in rooms:
                if author is not None and author == people.get(node):
                    rooms[node].add(room)
        broken += not (rooms[source] & rooms[target])
    return Finding("co-presence citations show both people in one room", not broken,
                   "every pair witnessed" if not broken else f"{broken} pair(s) without both authors",
                   "Re-run `conscience graph`: evidence must include both participants")


def check_gaps_are_recorded(conn) -> Finding:
    # Everyone M2 flagged must appear as a gap, or the graph reads as one-way.
    missing = _q(conn, """SELECT count(*) FROM person_reciprocity pr
        JOIN nodes n ON n.person_id = pr.person_id
        WHERE pr.sent_complete = 0 AND pr.direct_received > 0
          AND NOT EXISTS (SELECT 1 FROM graph_gaps g
                          WHERE g.node_id = n.id AND g.kind = 'sent_side_lost')""")
    return Finding("lost sides are written down", missing == 0,
                   "every one recorded" if not missing
                   else f"{missing} relationship(s) missing your side with nothing saying so",
                   "Without the gap, an absent edge reads as an absence of contact")


# --- reviews: judgement calls, for the owner ------------------------------------

def review_thin_places(conn) -> Finding:
    n = _q(conn, f"""SELECT count(*) FROM (
        SELECT target_id FROM edges WHERE type = 'mentions'
        GROUP BY target_id HAVING count(*) <= {WEAK_EVIDENCE})""")
    return Finding("places only one person named", n == 0,
                   f"{n} place(s) resting on a single person's messages",
                   "Real, but thin: one person's turn of phrase is not corroboration. "
                   "`conscience places --rejected` shows what the filter dropped nearby",
                   advisory=True)


def review_isolated_people(conn) -> Finding:
    people = _q(conn, "SELECT count(*) FROM nodes WHERE kind = 'person'")
    alone = _q(conn, "SELECT count(*) FROM nodes n WHERE n.kind = 'person' AND NOT EXISTS"
                     " (SELECT 1 FROM edges e WHERE e.source_id = n.id OR e.target_id = n.id)")
    share = alone / people if people else 0
    return Finding("people with no edge", share < ISOLATED_SHARE,
                   f"{alone} of {people} ({share:.0%})",
                   "Mostly contacts who never messaged here. Above half, suspect the build "
                   "rather than the address book",
                   advisory=True)


INVARIANTS = [check_evidence_exists, check_nodes_have_people, check_weights_match_m2,
              check_places_are_reachable, check_places_have_a_position_or_a_reason,
              check_undirected_edges_are_single,
              check_copresence_evidence_covers_both_people,
              check_gaps_are_recorded]
REVIEWS = [review_thin_places, review_isolated_people]


def run_checks(conn: sqlite3.Connection) -> list[Finding]:
    # No graph is not a failure — it is a step that has not been run yet.
    if not _has(conn, "nodes"):
        return [Finding("graph built", False, "not built yet",
                        "Run `uv run python -m conscience graph`", advisory=True)]
    return [check(conn) for check in INVARIANTS + REVIEWS]


def report(findings: list[Finding], stream=None) -> bool:
    # Print the findings. True when nothing that must hold is broken.
    import sys

    stream = stream or sys.stdout
    for f in findings:
        status = "ok  " if f.ok else ("review" if f.advisory else "FAIL")
        print(f"{status:>6}  {f.name}: {f.detail}", file=stream)
    problems = [f for f in findings if not f.ok and not f.advisory]
    open_calls = [f for f in findings if not f.ok and f.advisory]
    if problems or open_calls:
        print("\nWhat to do:", file=stream)
        for f in problems + open_calls:
            if f.fix:
                print(f"  - {f.name}\n       {f.fix}", file=stream)
    return not problems
