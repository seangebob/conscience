"""M2.3 + M2.4 + M2.5: handles become people.

Every key from M2.1 belongs to exactly one person. A key that Contacts knows
joins that contact's person (so a phone and an Apple ID on one card are one
human); every other key becomes an anonymous person named by its own handle.
Nothing is merged on a guess — merging two people is invisible in aggregate
reports and corrupts every number downstream, so cross-handle merging without
Contacts evidence is left to M2.6's suggestions and M2.7's overrides.

Three kinds come out of it:
  person        a human (phone / email / service-qualified username keys)
  organization  short codes, alphabetic SMS senders, Business Chat (M2.5)
  unknown       unclassifiable handles, excluded from relationship stats

The account owner is one person flagged `is_self`, built from every handle the
source saw messages sent from (M2.4).
"""

import sqlite3
from collections import Counter

from conscience.resolve import drop_downstream
from conscience.resolve.handles import BUSINESS, EMAIL, PHONE, SHORT_CODE, UNKNOWN, USERNAME
from conscience.resolve.overrides import Overrides, OverridesError, validate as validate_overrides

PERSON, ORGANIZATION = "person", "organization"

SCHEMA = [
    """CREATE TABLE persons (
        id         INTEGER PRIMARY KEY,
        name       TEXT,                  -- from Contacts; NULL when anonymous
        kind       TEXT NOT NULL CHECK (kind IN ('person', 'organization', 'unknown')),
        contact_id INTEGER REFERENCES contacts(id),
        is_self    INTEGER NOT NULL DEFAULT 0 CHECK (is_self IN (0, 1))
    )""",
    """CREATE TABLE person_handles (
        key       TEXT PRIMARY KEY,       -- a key belongs to exactly one person
        person_id INTEGER NOT NULL REFERENCES persons(id),
        kind      TEXT NOT NULL
    )""",
    "CREATE INDEX person_handles_person ON person_handles (person_id)",
    # Which person each message is with: the counterpart in a direct chat, the
    # sender in a group. A message you sent to a group has neither, because it
    # was addressed to no one in particular — so this view holds no sent group
    # messages at all. Counting `sum(is_from_me)` here therefore reads as "never
    # replied" for anyone you only talk to in groups. `person_reciprocity` below
    # is the surface to use for that question.
    """CREATE VIEW person_messages AS
       SELECT ph.person_id, m.id AS message_id, m.chat_kind, m.is_from_me, m.ts_unix
       FROM messages m
       JOIN handles h ON h.source = m.source AND h.raw = coalesce(m.counterpart, m.sender)
       JOIN handle_keys k ON k.handle_id = h.id
       JOIN person_handles ph ON ph.key = k.key""",
    # Who talks to whom, counted so that the direction actually means something.
    #
    # Only a direct chat has one recipient, so only direct messages carry a
    # reciprocal relationship; group traffic is co-presence and is counted
    # apart. `group_broadcast` attributes each group message you sent to every
    # member of that chat, which is why it must never be added to the direct
    # counts: one message becomes eight.
    #
    # `sent_unattributed` is the honest caveat. Some messages you sent have no
    # recipient recorded in the source at all, so they are missing from
    # `direct_sent` for whoever they were meant for. This counts the ones sent
    # within a day of a direct message with this person: an upper bound on what
    # could be missing, not an attribution. The same lost message is counted for
    # everyone it might have belonged to, deliberately.
    """CREATE TABLE person_reciprocity (
        person_id         INTEGER PRIMARY KEY REFERENCES persons(id),
        direct_received   INTEGER NOT NULL,
        direct_sent       INTEGER NOT NULL,
        group_authored    INTEGER NOT NULL,   -- group messages they wrote
        group_broadcast   INTEGER NOT NULL,   -- yours to a group they are in
        sent_unattributed INTEGER NOT NULL,   -- yours that lost their recipient
        -- 0 means the sent side cannot be trusted: nothing recorded, and lost
        -- messages nearby that could have been theirs. Nothing downstream may
        -- call such a relationship one-way. The raw counts are above for
        -- anyone wanting a stricter test than this floor.
        sent_complete     INTEGER GENERATED ALWAYS AS
                          (CASE WHEN direct_sent = 0 AND sent_unattributed > 0
                                THEN 0 ELSE 1 END) VIRTUAL
    )""",
]

# A day either side: close enough to be part of the same conversation.
UNATTRIBUTED_WINDOW = 86_400

RECIPROCITY = f"""
INSERT INTO person_reciprocity
       (person_id, direct_received, direct_sent, group_authored,
        group_broadcast, sent_unattributed)
WITH direct AS (
  SELECT person_id, sum(1 - is_from_me) AS received, sum(is_from_me) AS sent
    FROM person_messages WHERE chat_kind = 'direct' GROUP BY person_id),
grp AS (
  SELECT person_id, count(*) AS authored FROM person_messages
   WHERE chat_kind = 'group' AND is_from_me = 0 GROUP BY person_id),
broadcast AS (
  SELECT ph.person_id, count(DISTINCT m.id) AS n
    FROM messages m
    JOIN chat_members cm ON cm.chat_id = m.chat_id
    JOIN handles h ON h.source = m.source AND h.raw = cm.handle
    JOIN handle_keys k ON k.handle_id = h.id
    JOIN person_handles ph ON ph.key = k.key
   WHERE m.chat_kind = 'group' AND m.is_from_me = 1 GROUP BY ph.person_id),
orphan AS (
  SELECT m.id, m.ts_unix FROM messages m JOIN ingest_misses im
    ON im.message_id = m.id AND im.reason = 'unknown_recipient'),
nearby AS (
  SELECT pm.person_id, count(DISTINCT o.id) AS n
    FROM person_messages pm JOIN orphan o
      ON pm.chat_kind = 'direct' AND abs(o.ts_unix - pm.ts_unix) <= {UNATTRIBUTED_WINDOW}
   GROUP BY pm.person_id)
SELECT p.id, coalesce(d.received, 0), coalesce(d.sent, 0), coalesce(g.authored, 0),
       coalesce(b.n, 0), coalesce(nb.n, 0)
  FROM persons p
  LEFT JOIN direct d ON d.person_id = p.id
  LEFT JOIN grp g ON g.person_id = p.id
  LEFT JOIN broadcast b ON b.person_id = p.id
  LEFT JOIN nearby nb ON nb.person_id = p.id
"""

_KIND_OF_KEY = {PHONE: PERSON, EMAIL: PERSON, USERNAME: PERSON, SHORT_CODE: ORGANIZATION,
                BUSINESS: ORGANIZATION, UNKNOWN: UNKNOWN}


def _kind_for(key_kinds: set[str]) -> str:
    """A person is a person if any of their handles could belong to a human."""
    kinds = {_KIND_OF_KEY.get(k, UNKNOWN) for k in key_kinds}
    if PERSON in kinds:
        return PERSON
    if ORGANIZATION in kinds:
        return ORGANIZATION
    return UNKNOWN


def _apply_overrides(groups: dict[object, set[str]], overrides: Overrides,
                     known: set[str], self_keys: set[str]) -> tuple[dict[object, set[str]], dict]:
    """Merge and separate according to the owner's corrections.

    Self keys are protected: moving another identity into self hides that
    person's relationships, while moving a self key out manufactures a second
    non-self copy of the owner.
    """
    group_of = {key: group for group, keys in groups.items() for key in keys}
    applied = {
        "merges": 0,
        "separated": 0,
        "unknown_keys": sorted(overrides.keys_mentioned() - known),
        "incomplete_merges": [],
        "contact_merges": [],
    }

    def target_rank(group):
        if group == "self":
            return (0, "")
        if isinstance(group, tuple) and group[0] == "contact":
            return (1, f"{group[1]:020d}")
        return (2, repr(group))

    for merge in overrides.merges:
        missing = [key for key in merge if key not in group_of]
        if missing:
            applied["incomplete_merges"].append({"keys": list(merge), "missing": missing})
            continue
        present = [k for k in merge if k in group_of]
        if len(present) < 2:
            continue
        source_groups = {group_of[key] for key in present}
        if "self" in source_groups and source_groups != {"self"}:
            raise OverridesError("cannot merge another identity with your own handles")
        if len(source_groups) == 1:
            continue
        target = min(source_groups, key=target_rank)
        contact_ids = sorted(
            group[1] for group in source_groups
            if isinstance(group, tuple) and group[0] == "contact"
        )
        if len(contact_ids) > 1:
            applied["contact_merges"].append({
                "kept_contact_id": target[1],
                "merged_contact_ids": [i for i in contact_ids if i != target[1]],
            })
        for key in present:
            source_group = group_of[key]
            if source_group == target:
                continue
            for moved in groups.pop(source_group, set()):
                groups[target].add(moved)
                group_of[moved] = target
        applied["merges"] += 1

    for key in overrides.separate:
        if key in self_keys:
            raise OverridesError(f"cannot separate your own handle: {key}")
        group = group_of.get(key)
        if group is None or len(groups.get(group, ())) <= 1:
            continue
        groups[group].discard(key)
        groups[("separated", key)] = {key}
        group_of[key] = ("separated", key)
        applied["separated"] += 1

    return groups, applied


def _name_key(name: str | None) -> str | None:
    return (" ".join(name.casefold().split()) or None) if name else None


def _one_person_cards(contact_ids_by_key: dict[str, set[int]], names: dict[int, str | None],
                      kinds: dict[int, str], sources: dict[int, frozenset[str]]) -> dict[int, int]:
    """Cards that look like one person's, kept in more than one account.

    Contacts combines a card across databases only by its unique ID, and a
    person saved in both iCloud and Google has two. Two cards that share a
    handle look like one person when they carry the same name and kind, and
    every card in the group comes from a different Contacts database: a
    shared number alone could be a family landline or a typo, and two
    same-named cards in one account were kept apart on purpose. Even then,
    two people with one name can share a family number across accounts, so
    this only proposes: `resolve` never combines cards, and the owner confirms
    a group with [[merge]] in overrides.toml. Returns each card's group: the
    lowest id among the cards it looks like (itself if none).
    """
    parent = {c: c for ids in contact_ids_by_key.values() for c in ids}

    def find(c: int) -> int:
        while parent[c] != c:
            parent[c] = parent[parent[c]]
            c = parent[c]
        return c

    for ids in contact_ids_by_key.values():
        if len(ids) < 2:
            continue
        card_names = {_name_key(names.get(c)) for c in ids}
        if None in card_names or len(card_names) > 1 or len({kinds.get(c) for c in ids}) > 1:
            continue                       # a card without a name, or names or kinds that differ
        roots = sorted({find(c) for c in ids})
        for r in roots[1:]:
            parent[r] = roots[0]

    groups: dict[int, list[int]] = {}
    for c in parent:
        groups.setdefault(find(c), []).append(c)
    card_of = {}
    for root, cards in groups.items():
        seen: set[str] = set()
        one_account_each = True
        for c in cards:
            card_sources = sources.get(c, frozenset())
            if not card_sources or seen & card_sources:
                one_account_each = False       # source unknown, or two cards in one account
                break
            seen |= card_sources
        for c in cards:
            card_of[c] = root if one_account_each else c
    return card_of


def _groups_to_confirm(contact_ids_by_key: dict[str, set[int]], names, kinds, sources,
                       self_keys: set[str]) -> list[tuple[int, set[str]]]:
    """(representative card, every handle key) per group that looks like one person.

    Groups holding one of your own handles are left out: overrides cannot
    merge into your own identity, so there is nothing for you to confirm.
    """
    keys_of: dict[int, set[str]] = {}
    for key, ids in contact_ids_by_key.items():
        for c in ids:
            keys_of.setdefault(c, set()).add(key)
    groups: dict[int, set[str]] = {}
    sizes: Counter = Counter()
    for card, root in _one_person_cards(contact_ids_by_key, names, kinds, sources).items():
        groups.setdefault(root, set()).update(keys_of[card])
        sizes[root] += 1
    return sorted((root, keys) for root, keys in groups.items()
                  if sizes[root] > 1 and not keys & self_keys)


def _still_to_confirm(conn: sqlite3.Connection, groups: list[tuple[int, set[str]]]):
    """Drop the groups the owner has already confirmed: one named person holds every key."""
    if not _has_table(conn, "person_handles"):
        return groups
    left = []
    for root, keys in groups:
        holders = conn.execute(
            f"SELECT DISTINCT p.id, p.name FROM person_handles ph JOIN persons p ON p.id = ph.person_id"
            f" WHERE ph.key IN ({','.join('?' * len(keys))})", sorted(keys)).fetchall()
        if not (len(holders) == 1 and holders[0][1] is not None):
            left.append((root, keys))
    return left


def cards_to_confirm(conn: sqlite3.Connection) -> list[tuple[str, list[str]]]:
    """Each group of cards that looks like one person: (name, every handle key).

    Shows names and handles, so it is only for the owner's own terminal.
    """
    if not _has_table(conn, "contact_handles"):
        return []
    by_key: dict[str, set[int]] = {}
    names: dict[int, str | None] = {}
    kinds: dict[int, str] = {}
    sources: dict[int, frozenset[str]] = {}
    for key, contact_id, name, kind, card_sources in conn.execute(
        "SELECT ch.key, ch.contact_id, c.name, c.kind, c.sources"
        " FROM contact_handles ch JOIN contacts c ON c.id = ch.contact_id"
    ):
        by_key.setdefault(key, set()).add(contact_id)
        names[contact_id], kinds[contact_id] = name, kind
        sources[contact_id] = frozenset(x for x in (card_sources or "").split(",") if x)
    self_keys = {key for (key,) in conn.execute(
        "SELECT DISTINCT k.key FROM handle_keys k JOIN handles h ON h.id = k.handle_id"
        " WHERE h.is_self")}
    groups = _groups_to_confirm(by_key, names, kinds, sources, self_keys)
    return [(names[root], sorted(keys)) for root, keys in _still_to_confirm(conn, groups)]


def build_people(conn: sqlite3.Connection, overrides: Overrides | None = None, *,
                 manage_transaction: bool = True) -> dict:
    """Rebuild persons / person_handles from handle_keys, contacts and overrides."""
    overrides = validate_overrides(overrides or Overrides())
    conn.row_factory = sqlite3.Row
    key_kinds: dict[str, str] = {}
    self_keys: set[str] = set()
    for row in conn.execute(
        "SELECT k.key, k.kind, max(h.is_self) AS is_self FROM handle_keys k"
        " JOIN handles h ON h.id = k.handle_id GROUP BY k.key, k.kind"
    ):
        key_kinds[row["key"]] = row["kind"]
        if row["is_self"]:
            self_keys.add(row["key"])

    contact_ids_by_key: dict[str, set[int]] = {}
    contact_names: dict[int, str | None] = {}
    contact_kinds: dict[int, str] = {}
    contact_sources: dict[int, frozenset[str]] = {}
    if _has_table(conn, "contact_handles"):
        for row in conn.execute(
            "SELECT ch.key, ch.kind, ch.contact_id, c.name, c.kind AS contact_kind, c.sources"
            " FROM contact_handles ch JOIN contacts c ON c.id = ch.contact_id"
        ):
            contact_ids_by_key.setdefault(row["key"], set()).add(row["contact_id"])
            contact_names[row["contact_id"]] = row["name"]
            contact_kinds[row["contact_id"]] = row["contact_kind"]
            contact_sources[row["contact_id"]] = frozenset(
                s for s in (row["sources"] or "").split(",") if s)
            key_kinds.setdefault(row["key"], row["kind"])
    # Counted for the report, never applied: confirming one is the owner's call.
    candidate_groups = _groups_to_confirm(contact_ids_by_key, contact_names, contact_kinds,
                                          contact_sources, self_keys)
    shared_contact_keys = {
        key: contact_ids for key, contact_ids in contact_ids_by_key.items()
        if len(contact_ids) > 1
    }
    contact_of_key = {
        key: next(iter(contact_ids)) for key, contact_ids in contact_ids_by_key.items()
        if len(contact_ids) == 1
    }

    # Contacts is strong identity evidence: if any handle on a card is known to
    # be the owner, every handle on that same card belongs to the self group.
    self_contact_ids = {contact_of_key[key] for key in self_keys if key in contact_of_key}
    self_keys |= {
        key for key, contact_id in contact_of_key.items() if contact_id in self_contact_ids
    }

    # Group keys: one group per contact, one per unmatched key, one for the owner.
    groups: dict[object, set[str]] = {}
    for key in key_kinds:
        if key in self_keys:
            groups.setdefault("self", set()).add(key)
        elif key in contact_of_key:
            groups.setdefault(("contact", contact_of_key[key]), set()).add(key)
        else:
            groups.setdefault(("key", key), set()).add(key)

    groups, applied = _apply_overrides(groups, overrides, set(key_kinds), self_keys)

    counts: Counter = Counter()
    if manage_transaction:
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
    try:
        drop_downstream(conn, "people")
        for stmt in SCHEMA:
            conn.execute(stmt)
        for group, keys in groups.items():
            is_self = bool(keys & self_keys)
            contact_id = group[1] if isinstance(group, tuple) and group[0] == "contact" else None
            # The owner's own card, if Contacts has one, still names the owner.
            if is_self:
                contact_id = next((contact_of_key[k] for k in keys if k in contact_of_key), None)
            name = contact_names.get(contact_id) if contact_id is not None else None
            kind = _kind_for({key_kinds[k] for k in keys})
            if is_self:
                kind = PERSON
            elif contact_id is not None and contact_kinds.get(contact_id) == ORGANIZATION:
                kind = ORGANIZATION
            name_overrides = {overrides.names[key] for key in keys if key in overrides.names}
            kind_overrides = {overrides.kinds[key] for key in keys if key in overrides.kinds}
            if len(name_overrides) > 1:
                raise OverridesError(
                    f"conflicting name overrides for one person: {', '.join(sorted(keys))}")
            if len(kind_overrides) > 1:
                raise OverridesError(
                    f"conflicting kind overrides for one person: {', '.join(sorted(keys))}")
            if name_overrides:
                name = next(iter(name_overrides))
            if kind_overrides:
                kind = next(iter(kind_overrides))
            cur = conn.execute(
                "INSERT INTO persons (name, kind, contact_id, is_self) VALUES (?, ?, ?, ?)",
                (name, kind, contact_id, int(is_self)))
            conn.executemany(
                "INSERT INTO person_handles (key, person_id, kind) VALUES (?, ?, ?)",
                [(k, cur.lastrowid, key_kinds[k]) for k in sorted(keys)])
            counts[kind] += 1
            if name:
                counts["named"] += 1
            if len(keys) > 1:
                counts["multi_handle"] += 1
        conn.execute(RECIPROCITY)
        report = _report(conn, counts)
        report["shared_contact_keys"] = len(shared_contact_keys)
        report["contact_cards_to_confirm"] = len(_still_to_confirm(conn, candidate_groups))
        report["overrides_applied"] = applied
        if manage_transaction:
            conn.execute("COMMIT")
    except BaseException:
        if manage_transaction:
            conn.execute("ROLLBACK")
        raise
    return report


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _report(conn: sqlite3.Connection, counts: Counter) -> dict:
    q = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    people = q(f"SELECT count(*) FROM persons WHERE kind = '{PERSON}' AND is_self = 0")
    named = q(f"SELECT count(*) FROM persons WHERE kind = '{PERSON}' AND name IS NOT NULL"
              " AND is_self = 0")
    attributable = q("SELECT count(*) FROM messages WHERE coalesce(counterpart, sender) IS NOT NULL")
    resolved = q("SELECT count(*) FROM person_messages")
    return {
        "persons": q("SELECT count(*) FROM persons"),
        "people": people,
        "named": named,
        "anonymous": people - named,
        "organizations": q(f"SELECT count(*) FROM persons WHERE kind = '{ORGANIZATION}'"),
        "unknown": q(f"SELECT count(*) FROM persons WHERE kind = '{UNKNOWN}'"),
        "self_handles": q("SELECT count(*) FROM person_handles ph JOIN persons p"
                          " ON p.id = ph.person_id WHERE p.is_self = 1"),
        "multi_handle_people": q(
            "SELECT count(*) FROM persons p WHERE p.kind = 'person' AND p.is_self = 0"
            " AND (SELECT count(*) FROM person_handles ph WHERE ph.person_id = p.id) > 1"),
        "messages_attributable": attributable,
        "messages_resolved": resolved,
        "messages_with_people": q(
            f"SELECT count(*) FROM person_messages pm JOIN persons p ON p.id = pm.person_id"
            f" WHERE p.kind = '{PERSON}' AND p.is_self = 0"),
    }


def format_report(report: dict) -> str:
    coverage = (report["messages_resolved"] / report["messages_attributable"]
                if report["messages_attributable"] else None)
    return (
        f"people                     {report['people']:>6,}"
        f"   ({report['named']:,} named, {report['anonymous']:,} anonymous)\n"
        f"organizations              {report['organizations']:>6,}"
        f"   (short codes, business senders — excluded from relationships)\n"
        f"unclassified               {report['unknown']:>6,}\n"
        f"people with >1 handle      {report['multi_handle_people']:>6,}\n"
        f"shared Contact keys        {report.get('shared_contact_keys', 0):>6,}"
        "   (on more than one card: anonymous unless named in overrides.toml)\n"
        f"  ...one person, to confirm {report.get('contact_cards_to_confirm', 0):>5,}"
        "   (same name on cards in different accounts; `conscience suggestions` lists them)\n"
        f"your own handles           {report['self_handles']:>6,}\n"
        f"messages attributed        {report['messages_resolved']:>6,} of "
        f"{report['messages_attributable']:,}"
        + (f" ({coverage:.1%})" if coverage is not None else "")
        + f"\n  ...to real people        {report['messages_with_people']:>6,}"
        + _overrides_line(report.get("overrides_applied"))
    )


def _overrides_line(applied: dict | None) -> str:
    if not applied:
        return ""
    line = ""
    if applied["merges"] or applied["separated"]:
        line += (f"\noverrides applied          {applied['merges']} merge(s),"
                 f" {applied['separated']} separation(s)")
    if applied.get("contact_merges"):
        line += (f"\n  !! {len(applied['contact_merges'])} override merge(s) joined multiple"
                 " Contact cards; one Contact name was kept")
    if applied.get("incomplete_merges"):
        line += (f"\n  !! {len(applied['incomplete_merges'])} merge(s) skipped because one or"
                 " more keys match no handle")
    if applied["unknown_keys"]:
        line += (f"\n  !! {len(applied['unknown_keys'])} key(s) in overrides match no handle"
                 " — check for typos")
    return line
