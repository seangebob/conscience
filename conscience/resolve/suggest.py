"""M2.6: propose merges for handles Contacts cannot link — evidence only, never automatic.

The 20 email handles here are Apple IDs belonging to people who also text from
a phone. Nothing in the data links them: `person_centric_id` is empty, Contacts
holds one email, and no email local-part resembles any contact name. So the
only evidence left is behavioural, and behavioural evidence is weak.

A wrong merge fuses two people into one node and is invisible afterwards: every
frequency, ranking and edge weight is quietly wrong. So this module only ranks
candidates and shows its working. Confirming one is a human act (M2.7).

Signals, in order of how much they are worth:
  disqualifier  both appear in the same group chat -> different people, dropped
  same_group    one stopped posting in a group when the other started there
  circle        they share the people they are in group chats with (Jaccard)
  handoff       their activity windows do not overlap, and are close together
"""

import json
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field

DAY = 86_400
HANDOFF_MAX_GAP_DAYS = 180
MIN_MESSAGES = 10          # below this, any pattern is noise
MIN_SCORE = 2


@dataclass
class Profile:
    person_id: int
    key: str
    kind: str
    name: str | None
    messages: int = 0
    first_ts: int | None = None
    last_ts: int | None = None
    group_chats: set[int] = field(default_factory=set)
    circle: set[int] = field(default_factory=set)      # people met in those chats


@dataclass
class Suggestion:
    email_key: str
    candidate_key: str
    candidate_name: str | None
    score: int
    evidence: list[str]
    evidence_message_ids: list[int] = field(default_factory=list)


from conscience.resolve import drop_downstream
SCHEMA = [
    """CREATE TABLE merge_suggestions (
        email_key     TEXT NOT NULL,
        candidate_key TEXT NOT NULL,
        score         INTEGER NOT NULL,
        evidence      TEXT NOT NULL,     -- JSON list, human-readable
        evidence_message_ids TEXT NOT NULL,  -- JSON message ids supporting timing/group evidence
        PRIMARY KEY (email_key, candidate_key)
    )""",
]


def _profiles(conn: sqlite3.Connection) -> list[Profile]:
    conn.row_factory = sqlite3.Row
    profiles: list[Profile] = []
    by_person: dict[int, list[Profile]] = defaultdict(list)
    for row in conn.execute(
        "SELECT ph.key, ph.kind, p.id, p.name FROM person_handles ph"
        " JOIN persons p ON p.id = ph.person_id"
        " WHERE p.kind = 'person' AND p.is_self = 0 ORDER BY p.id, ph.key"
    ):
        profile = Profile(row["id"], row["key"], row["kind"], row["name"])
        profiles.append(profile)
        by_person[row["id"]].append(profile)

    for row in conn.execute(
        "SELECT person_id, count(*) n, min(ts_unix) first, max(ts_unix) last"
        " FROM person_messages GROUP BY person_id"
    ):
        for profile in by_person.get(row["person_id"], ()):
            profile.messages = row["n"]
            profile.first_ts = row["first"]
            profile.last_ts = row["last"]

    members: dict[int, set[int]] = defaultdict(set)
    for row in conn.execute(
        "SELECT c.id AS chat_id, ph.person_id FROM chat_members cm"
        " JOIN chats c ON c.id = cm.chat_id"
        " JOIN handles h ON h.source = c.source AND h.raw = cm.handle"
        " JOIN handle_keys k ON k.handle_id = h.id"
        " JOIN person_handles ph ON ph.key = k.key"
        " JOIN persons p ON p.id = ph.person_id"
        " WHERE c.kind = 'group' AND p.kind = 'person' AND p.is_self = 0"
    ):
        members[row["chat_id"]].add(row["person_id"])
        for profile in by_person.get(row["person_id"], ()):
            profile.group_chats.add(row["chat_id"])

    for people in members.values():
        for person_id in people:
            for profile in by_person.get(person_id, ()):
                profile.circle |= people - {person_id}
    return profiles


def _group_posting_windows(conn: sqlite3.Connection) -> dict[tuple[int, int], tuple[int, int]]:
    """(person, group chat) -> first and last time they posted there."""
    windows = {}
    for row in conn.execute(
        "SELECT pm.person_id, m.chat_id, min(pm.ts_unix) first, max(pm.ts_unix) last"
        " FROM person_messages pm JOIN messages m ON m.id = pm.message_id"
        " WHERE pm.chat_kind = 'group' AND m.chat_id IS NOT NULL"
        " GROUP BY pm.person_id, m.chat_id"
    ):
        windows[(row[0], row[1])] = (row[2], row[3])
    return windows


def score_pair(email: Profile, phone: Profile, windows) -> tuple[int, list[str]]:
    """Score one candidate pairing. Returns (score, evidence); score 0 means no.

    A shared social circle is the only signal strong enough to open a case.
    Non-overlapping activity is true of most unrelated pairs — as a lone signal
    it pairs a busy handle with half the address book — so it can only add to a
    circle match, never stand in for one. The exception is a handle switch
    visible inside one group chat, which is specific enough to count on its own.
    """
    if email.messages < MIN_MESSAGES or phone.messages < MIN_MESSAGES:
        return 0, []

    score = 0
    evidence: list[str] = []

    shared = email.group_chats & phone.group_chats
    handoff_gaps: list[float] = []
    for chat_id in shared:
        a = windows.get((email.person_id, chat_id))
        b = windows.get((phone.person_id, chat_id))
        if not a or not b:
            # Membership without posting windows cannot prove overlap or a switch.
            continue
        if not (a[1] < b[0] or b[1] < a[0]):
            # Active in the same chat at the same time: two different people.
            return 0, ["both active in the same group chat: different people"]
        gap = abs(b[0] - a[1] if a[1] < b[0] else a[0] - b[1]) / DAY
        if gap <= HANDOFF_MAX_GAP_DAYS:
            handoff_gaps.append(gap)
    if handoff_gaps:
        # Multiple shared chats support one handle-switch hypothesis; they do
        # not represent independent evidence and must not stack without bound.
        score += 2
        evidence.append(
            f"handoff across {len(handoff_gaps)} shared group chat(s), "
            f"closest activity {min(handoff_gaps):.0f} days apart")

    email_circle = email.circle - {phone.person_id}
    phone_circle = phone.circle - {email.person_id}
    union = email_circle | phone_circle
    overlap = len(email_circle & phone_circle) / len(union) if union else 0.0
    if overlap >= 0.5:
        score += 2
        evidence.append(f"same social circle: {overlap:.0%} of group contacts shared")
    elif overlap >= 0.25:
        score += 1
        evidence.append(f"overlapping social circle: {overlap:.0%} shared")

    if not score:
        # No structural link. Timing alone proves nothing.
        return 0, []

    if None not in (email.first_ts, email.last_ts, phone.first_ts, phone.last_ts):
        if email.last_ts <= phone.first_ts:
            gap, order = (phone.first_ts - email.last_ts) / DAY, "email first"
        elif phone.last_ts <= email.first_ts:
            gap, order = (email.first_ts - phone.last_ts) / DAY, "phone first"
        else:
            gap = order = None
        if gap is not None and gap <= HANDOFF_MAX_GAP_DAYS:
            score += 1
            evidence.append(f"activity does not overlap, {order}, {gap:.0f} days apart")
    if min(email.messages, phone.messages) >= 50:
        score += 1
        evidence.append(f"both are substantial: {email.messages} and {phone.messages} messages")

    return score, evidence


def _evidence_message_ids(conn: sqlite3.Connection, *profiles: Profile) -> list[int]:
    """Boundary messages supporting activity-window and group evidence."""
    message_ids: set[int] = set()
    for profile in profiles:
        for direction in ("ASC", "DESC"):
            message_ids.update(row[0] for row in conn.execute(
                "SELECT message_id FROM person_messages WHERE person_id = ?"
                f" ORDER BY ts_unix {direction}, message_id {direction} LIMIT 2",
                (profile.person_id,),
            ))
        for chat_id in sorted(profile.group_chats):
            for direction in ("ASC", "DESC"):
                row = conn.execute(
                    "SELECT pm.message_id FROM person_messages pm"
                    " JOIN messages m ON m.id = pm.message_id"
                    " WHERE pm.person_id = ? AND m.chat_id = ?"
                    f" ORDER BY pm.ts_unix {direction}, pm.message_id {direction} LIMIT 1",
                    (profile.person_id, chat_id),
                ).fetchone()
                if row:
                    message_ids.add(row[0])
    return sorted(message_ids)


def suggest_merges(conn: sqlite3.Connection, min_score: int = MIN_SCORE, *,
                   manage_transaction: bool = True) -> list[Suggestion]:
    profiles = _profiles(conn)
    windows = _group_posting_windows(conn)
    phone_by_person: dict[int, Profile] = {}
    for profile in profiles:
        if profile.kind == "phone":
            phone_by_person.setdefault(profile.person_id, profile)
    people_with_phone = set(phone_by_person)
    emails = [
        p for p in profiles
        if p.kind == "email" and p.name is None and p.person_id not in people_with_phone
    ]
    phones = list(phone_by_person.values())

    suggestions: list[Suggestion] = []
    for email in emails:
        for phone in phones:
            if email.person_id == phone.person_id:
                continue
            score, evidence = score_pair(email, phone, windows)
            if score >= min_score:
                suggestions.append(Suggestion(
                    email.key, phone.key, phone.name, score, evidence,
                    _evidence_message_ids(conn, email, phone),
                ))
    suggestions.sort(key=lambda s: (-s.score, s.email_key, s.candidate_key))

    if manage_transaction:
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
    try:
        drop_downstream(conn, "suggest")
        for stmt in SCHEMA:
            conn.execute(stmt)
        conn.executemany(
            "INSERT INTO merge_suggestions"
            " (email_key, candidate_key, score, evidence, evidence_message_ids)"
            " VALUES (?, ?, ?, ?, ?)",
            [(s.email_key, s.candidate_key, s.score, json.dumps(s.evidence),
              json.dumps(s.evidence_message_ids)) for s in suggestions])
        if manage_transaction:
            conn.execute("COMMIT")
    except BaseException:
        if manage_transaction:
            conn.execute("ROLLBACK")
        raise
    return suggestions


def report(conn: sqlite3.Connection, suggestions: list[Suggestion]) -> dict:
    unmatched = conn.execute(
        "SELECT count(*) FROM person_handles ph JOIN persons p ON p.id = ph.person_id"
        " WHERE ph.kind = 'email' AND p.name IS NULL AND p.is_self = 0"
        " AND NOT EXISTS (SELECT 1 FROM person_handles phone"
        "                 WHERE phone.person_id = ph.person_id AND phone.kind = 'phone')"
    ).fetchone()[0]
    return {
        "unnamed_email_handles": unmatched,
        "with_candidates": len({s.email_key for s in suggestions}),
        "suggestions": len(suggestions),
        "strongest_score": max((s.score for s in suggestions), default=0),
    }


def format_report(report: dict) -> str:
    return (
        f"unnamed email handles      {report['unnamed_email_handles']:>6,}\n"
        f"  with merge candidates    {report['with_candidates']:>6,}"
        f"   ({report['suggestions']:,} suggestions,"
        f" best score {report['strongest_score']})\n"
        "  -> nothing is merged automatically; review with `conscience suggestions`"
    )
