"""M2.8: check the resolution before anything is built on top of it.

Two halves. The invariants are facts the data must satisfy — if one fails, the
graph is wrong and every later number inherits it. The reviews are judgement
calls a machine cannot settle: a person who should be named, a service that
answers back, two cards for one human. They are counted, never guessed at, and
they point at `overrides.toml`.

Identity itself stays with the owner: no query can tell whether two numbers are
the same person. `conscience people` prints the top correspondents for that.
"""

import sqlite3
from dataclasses import dataclass

HIGH_VOLUME = 100          # an anonymous person worth naming
ONE_WAY_VOLUME = 20        # below this, a lopsided count says nothing
REPLIES_TO_A_SERVICE = 5   # a "service" you answer this often is probably a person


@dataclass
class Finding:
    name: str
    ok: bool
    detail: str
    fix: str = ""
    advisory: bool = False   # a judgement call, not a broken invariant


def _q(conn: sqlite3.Connection, sql: str):
    return conn.execute(sql).fetchone()[0]


# --- invariants: these must hold -------------------------------------------------

def check_one_person_per_key(conn) -> Finding:
    stray = _q(conn, "SELECT count(*) FROM handle_keys k"
                     " WHERE NOT EXISTS (SELECT 1 FROM person_handles ph WHERE ph.key = k.key)")
    return Finding("every handle belongs to a person", stray == 0,
                   "all keys mapped" if not stray else f"{stray} handle(s) map to nobody",
                   "Re-run `conscience resolve`")


def check_no_empty_people(conn) -> Finding:
    empty = _q(conn, "SELECT count(*) FROM persons p WHERE NOT EXISTS"
                     " (SELECT 1 FROM person_handles ph WHERE ph.person_id = p.id)")
    return Finding("every person has a handle", empty == 0,
                   "no empty people" if not empty else f"{empty} person(s) with no handle")


def check_messages_resolved(conn) -> Finding:
    attributable = _q(conn, "SELECT count(*) FROM messages"
                            " WHERE coalesce(counterpart, sender) IS NOT NULL")
    resolved = _q(conn, "SELECT count(*) FROM person_messages")
    return Finding("messages attributed to someone", resolved == attributable,
                   f"{resolved:,} of {attributable:,}",
                   "A message whose handle resolves to nobody would vanish from every stat")


def check_reciprocity_matches_messages(conn) -> Finding:
    """The direct counts must add up to the direct messages they came from."""
    counted = _q(conn, "SELECT coalesce(sum(direct_received + direct_sent), 0)"
                       " FROM person_reciprocity")
    actual = _q(conn, "SELECT count(*) FROM person_messages WHERE chat_kind = 'direct'")
    return Finding("reciprocity counts the real messages", counted == actual,
                   f"{counted:,} of {actual:,} direct messages counted",
                   "Re-run `conscience resolve`: relationship direction is computed from these")


def check_single_self(conn) -> Finding:
    """Two selves means the collapse broke; none means the source never said."""
    selves = _q(conn, "SELECT count(*) FROM persons WHERE is_self = 1")
    return Finding("you are exactly one person", selves == 1,
                   f"{selves} self person(s)",
                   "Every handle you send from should collapse into one; check handles.is_self"
                   if selves > 1 else
                   "No source reported the handles you send from, so your own messages "
                   "may count as a correspondent",
                   advisory=selves == 0)


def check_self_not_a_correspondent(conn) -> Finding:
    own = _q(conn, "SELECT count(*) FROM person_messages pm JOIN persons p ON p.id = pm.person_id"
                   " WHERE p.is_self = 1")
    return Finding("your own handles are not counterparts", own == 0,
                   "none" if not own else f"{own:,} message(s) counted against yourself",
                   "Notes to self inflate one relationship; confirm with `conscience people`",
                   advisory=True)


def check_contacts_used(conn) -> Finding:
    unmatched = _q(conn, "SELECT count(DISTINCT ch.contact_id) FROM contact_handles ch"
                         " WHERE NOT EXISTS (SELECT 1 FROM person_handles ph WHERE ph.key = ch.key)")
    return Finding("contacts reached the graph", unmatched == 0,
                   "all contact handles mapped" if not unmatched
                   else f"{unmatched} contact(s) whose handles map to nobody")


# --- reviews: judgement calls, for the owner ------------------------------------

def review_anonymous_volume(conn) -> Finding:
    n = _q(conn, f"""SELECT count(*) FROM (
        SELECT p.id FROM persons p JOIN person_messages pm ON pm.person_id = p.id
        WHERE p.kind = 'person' AND p.name IS NULL AND p.is_self = 0
        GROUP BY p.id HAVING count(*) >= {HIGH_VOLUME})""")
    return Finding("anonymous people worth naming", n == 0,
                   f"{n} person(s) with {HIGH_VOLUME}+ messages and no name",
                   "Name them in overrides.toml ([name]) so the narrative can use it",
                   advisory=True)


def review_chatty_organizations(conn) -> Finding:
    n = _q(conn, f"""SELECT count(*) FROM (
        SELECT p.id FROM persons p JOIN person_messages pm ON pm.person_id = p.id
        WHERE p.kind = 'organization' AND pm.is_from_me = 1
        GROUP BY p.id HAVING count(*) >= {REPLIES_TO_A_SERVICE})""")
    return Finding("services you talk back to", n == 0,
                   f"{n} organization(s) you replied to {REPLIES_TO_A_SERVICE}+ times",
                   "Probably people, not services: reclassify in overrides.toml ([kind])",
                   advisory=True)


def review_unknown_with_traffic(conn) -> Finding:
    n = _q(conn, """SELECT count(*) FROM persons p JOIN person_messages pm ON pm.person_id = p.id
        WHERE p.kind = 'unknown'""")
    people = _q(conn, "SELECT count(*) FROM persons WHERE kind = 'unknown'")
    return Finding("unclassified handles", people == 0,
                   f"{people} handle(s) carrying {n:,} message(s)",
                   "Decide each in overrides.toml ([kind]); until then they are excluded",
                   advisory=True)


def review_duplicate_names(conn) -> Finding:
    n = _q(conn, """SELECT count(*) FROM (
        SELECT name FROM persons WHERE name IS NOT NULL AND kind = 'person'
        GROUP BY name HAVING count(*) > 1)""")
    return Finding("one name, two people", n == 0,
                   f"{n} name(s) held by more than one person",
                   "Two Contacts cards for one human: merge them in overrides.toml ([[merge]])",
                   advisory=True)


def review_one_way_relationships(conn) -> Finding:
    """People who look one-way only because your half of it was never recorded."""
    n = _q(conn, f"""SELECT count(*) FROM person_reciprocity pr
        JOIN persons p ON p.id = pr.person_id
        WHERE p.kind = 'person' AND p.is_self = 0 AND pr.sent_complete = 0
          AND pr.direct_received >= {ONE_WAY_VOLUME}""")
    return Finding("relationships missing your side", n == 0,
                   f"{n} person(s) who wrote {ONE_WAY_VOLUME}+ times with no reply recorded",
                   "The source lost the recipient on some messages you sent, so these may "
                   "not be one-way at all — nothing downstream may call them that",
                   advisory=True)


def review_merged_overlap(conn) -> Finding:
    """A merged person whose handles were both busy in the same week is worth a look."""
    # Each message is attributed to the handle it actually came from — joining
    # a person's handles against their messages would pair every handle with
    # every message and flag every merge.
    n = _q(conn, """SELECT count(*) FROM (
        SELECT ph.person_id, strftime('%Y-%W', m.ts_unix, 'unixepoch') week
        FROM messages m
        JOIN handles h ON h.source = m.source AND h.raw = coalesce(m.counterpart, m.sender)
        JOIN handle_keys k ON k.handle_id = h.id
        JOIN person_handles ph ON ph.key = k.key
        GROUP BY ph.person_id, week
        HAVING count(DISTINCT k.key) > 1 AND count(*) > 10)""")
    return Finding("merged handles active at once", n == 0,
                   f"{n} person-week(s) where two handles of one person were both busy",
                   "Legitimate for two devices; a wrong merge looks exactly like this too",
                   advisory=True)


INVARIANTS = [check_one_person_per_key, check_no_empty_people, check_messages_resolved,
              check_reciprocity_matches_messages, check_single_self, check_contacts_used]
REVIEWS = [check_self_not_a_correspondent, review_anonymous_volume, review_chatty_organizations,
           review_unknown_with_traffic, review_duplicate_names, review_merged_overlap,
           review_one_way_relationships]


def run_checks(conn: sqlite3.Connection) -> list[Finding]:
    return [check(conn) for check in INVARIANTS + REVIEWS]


def coverage(conn: sqlite3.Connection) -> dict:
    total = _q(conn, "SELECT count(*) FROM person_messages")
    named = _q(conn, "SELECT count(*) FROM person_messages pm JOIN persons p ON p.id = pm.person_id"
                     " WHERE p.name IS NOT NULL")
    top20 = _q(conn, """SELECT coalesce(sum(n), 0) FROM (
        SELECT count(*) n FROM person_messages pm JOIN persons p ON p.id = pm.person_id
        WHERE p.kind = 'person' AND p.is_self = 0
        GROUP BY p.id ORDER BY n DESC LIMIT 20)""")
    return {"messages": total, "with_named_people": named, "top20_messages": top20,
            "named_share": named / total if total else None,
            "top20_share": top20 / total if total else None}


def report(findings: list[Finding], stats: dict, stream=None) -> bool:
    import sys
    stream = stream or sys.stdout
    for f in findings:
        status = "ok  " if f.ok else ("review" if f.advisory else "FAIL")
        print(f"{status:>6}  {f.name}: {f.detail}", file=stream)
    problems = [f for f in findings if not f.ok and not f.advisory]
    reviews = [f for f in findings if not f.ok and f.advisory]
    if problems or reviews:
        print("\nWhat to do:", file=stream)
        for f in problems + reviews:
            if f.fix:
                print(f"  - {f.name}\n       {f.fix}", file=stream)
    if stats["named_share"] is not None:
        print(f"\n{stats['named_share']:.0%} of attributed messages are with people you have "
              f"a name for; your top 20 correspondents account for "
              f"{stats['top20_share']:.0%}.", file=stream)
    print("\nInvariants passed." if not problems else "\nInvariants FAILED.", file=stream)
    print("Identity is yours to confirm: `conscience people` lists the top 20 by volume.",
          file=stream)
    return not problems
