"""M5.3: for each relationship, the handful of windows worth narrating.

The candidates are the moments a story of a relationship is made of, and each
one carries which moment it is:

  earliest   the first exchanges on record — "on record", because this Mac's
             history starts in October 2023, not when anyone met
  busiest    the four weeks with the most messages
  change     either side of each change M4 dated: the last exchange before it
             went quiet, the first when it picked up
  latest     where it stands now
  place      exchanges where a place M3 kept comes up
  elsewhere  only once the moments above run out: the rest of the relationship,
             so a steady one with no changes is not read from its two ends alone

From those, K windows are picked one at a time, taking turns: one for each
moment in that order, then a second for each, and so on — a moment skips its
turn while enough of the windows already picked stand for it. Filling the
spare places from all candidates at once let the busiest stretch, which has
the most, take two thirds of them (132 of 200); taking turns keeps the arc.
Within a turn, the pick is the window that says the most while being least
like what was already picked — maximal marginal relevance — so a narrator is
not handed five versions of the same night.

"Says the most" is kept plain enough to check: the words in a window, counting
up to a typical full window's worth (the median five-message window here holds
23), with a window that has only one of you in it counting half. A lone "lol"
scores near zero; five real messages each way score one. "Least like" is the
cosine of the two windows' embeddings.
"""

import json
import sqlite3
from collections import Counter
from dataclasses import dataclass, field

import numpy as np

from conscience.retrieve import drop_selections, model
from conscience.retrieve.index import Index
from conscience.signal.frequency import WEEK

K = 8                    # windows per relationship
EARLIEST = 3             # the first few windows on record count as "earliest"
LATEST = 3
BUSIEST_WEEKS = 4
SUBSTANCE_WORDS = 25     # a full window's worth of words: the median here is 23
ONE_SIDED = 0.5          # a window with only one of you in it counts half
LAMBDA = 0.7             # how much a pick weighs substance against being new

SCHEMA = [
    """CREATE TABLE selections (
        person_id      INTEGER NOT NULL,
        chat_kind      TEXT NOT NULL,
        rank           INTEGER NOT NULL,      -- the order picked, from 0
        window_id      INTEGER NOT NULL REFERENCES windows(id),
        picked_for     TEXT NOT NULL,         -- the moment it was picked to stand for
        anchors        TEXT NOT NULL,         -- JSON: every moment it stands for
        relevance      REAL NOT NULL,
        max_similarity REAL,                  -- to those picked before; NULL for the first
        PRIMARY KEY (person_id, chat_kind, rank),
        UNIQUE (person_id, chat_kind, window_id),
        FOREIGN KEY (person_id, chat_kind) REFERENCES relationships (person_id, chat_kind),
        CHECK (json_array_length(anchors) > 0)
    )""",
]


@dataclass
class Window:
    id: int
    first_ts: int
    words: int
    from_me: int
    theirs: int               # messages in it from the other person
    message_ids: list[int] = field(default_factory=list)

    @property
    def exchange(self) -> bool:
        return self.from_me > 0 and self.theirs > 0


def relevance(w: Window) -> float:
    return min(1.0, w.words / SUBSTANCE_WORDS) * (1.0 if w.exchange else ONE_SIDED)


def busiest_stretch(weeks: list[tuple[int, int]]) -> tuple[int, int] | None:
    """(start, end) of the BUSIEST_WEEKS-long run with the most messages; the
    earliest such run on a tie. `weeks` is (week_start, messages), in order."""
    counts = [n for _, n in weeks]
    if not counts or not any(counts):
        return None
    span = min(BUSIEST_WEEKS, len(counts))
    totals = [sum(counts[i:i + span]) for i in range(len(counts) - span + 1)]
    start = totals.index(max(totals))
    return weeks[start][0], weeks[start][0] + span * WEEK


def anchors_for(cands: list[Window], *, weeks, changes, place_messages) -> dict[str, list[int]]:
    """Each moment, and the candidate windows that stand for it, in pick order.

    `changes` is (week, week_start, last_before, first_after) per changepoint.
    A change's window is the one holding the message M4 cited either side of
    it, and its neighbour further from the change. When the cited message had
    no text, and so no window, the nearest window on that side stands in.
    """
    groups: dict[str, list[int]] = {"earliest": [w.id for w in cands[:EARLIEST]]}
    stretch = busiest_stretch(weeks)
    if stretch:
        groups["busiest"] = [w.id for w in cands if stretch[0] <= w.first_ts < stretch[1]]
    where = {m: i for i, w in enumerate(cands) for m in w.message_ids}
    for week, week_start, last_before, first_after in changes:
        before = where.get(last_before)
        if before is None and last_before is not None:
            earlier = [i for i, w in enumerate(cands) if w.first_ts < week_start]
            before = earlier[-1] if earlier else None
        after = where.get(first_after)
        if after is None and first_after is not None:
            later = [i for i, w in enumerate(cands) if w.first_ts >= week_start]
            after = later[0] if later else None
        if before is not None:
            groups[f"change:{week}:before"] = [cands[i].id for i in (before, before - 1) if i >= 0]
        if after is not None:
            groups[f"change:{week}:after"] = [cands[i].id for i in (after, after + 1)
                                             if i < len(cands)]
    groups["latest"] = [w.id for w in cands[-LATEST:]]
    groups["place"] = [w.id for w in cands if any(m in place_messages for m in w.message_ids)]
    return {name: ids for name, ids in groups.items() if ids}


def slot(anchor: str) -> str:
    """The moment an anchor fills: both sides of one change fill one slot."""
    return anchor.rsplit(":", 1)[0] if anchor.startswith("change:") else anchor


def pick(groups: dict[str, list[int]], rel: dict[int, float], index: Index,
         first_ts: dict[int, int], k: int = K,
         everything: list[int] = (), *,
         text_hashes: dict[int, str] | None = None) -> list[tuple[int, str, float | None]]:
    """(window, slot it filled, its highest similarity to earlier picks), in order.

    `everything` is all of the relationship's windows: the moments are picked
    from first, and the rest only once they run out."""
    anchored = list(dict.fromkeys(w for ids in groups.values() for w in ids))
    pool = list(dict.fromkeys([*anchored, *everything]))
    if not pool:
        return []
    at = {w: i for i, w in enumerate(pool)}
    closest = np.full(len(pool), -np.inf)          # max similarity to anything picked
    chosen: list[tuple[int, str, float | None]] = []
    used_texts: set = set()
    text_key = text_hashes if text_hashes is not None else {w: w for w in pool}
    standing: Counter = Counter()                  # picks that stand for each moment

    def remaining(ids: list[int]) -> list[int]:
        return [w for w in ids if text_key[w] not in used_texts]

    def best(ids: list[int]) -> int:
        return max(remaining(ids), key=lambda w: (
            LAMBDA * rel[w] - (1 - LAMBDA) * max(closest[at[w]], 0.0),
            -first_ts[w], -w))

    def take(w: int, why: str) -> None:
        chosen.append((w, why, None if not chosen else float(closest[at[w]])))
        used_texts.add(text_key[w])
        # Only similarity to the at-most-K chosen windows is ever needed.
        # Materializing pool x pool made long histories require gigabytes.
        np.maximum(closest, index.similarity(pool, [w])[:, 0], out=closest)
        standing.update({slot(a) for a, ids in groups.items() if w in ids})

    members = {}
    for anchor, ids in groups.items():
        members.setdefault(slot(anchor), []).extend(ids)
    turn = 0
    while len(chosen) < min(k, len(anchored)):
        moved = False
        for name, ids in members.items():
            if len(chosen) == k:
                break
            if standing[name] > turn or not remaining(ids):
                continue       # already stood for this turn, or nothing left
            take(best(ids), name)
            moved = True
        if not moved:
            break
        turn += 1
    while len(chosen) < min(k, len(pool)) and remaining(pool):
        take(best(pool), "elsewhere")
    return chosen


def _load(conn: sqlite3.Connection):
    windows = {r[0]: r for r in conn.execute(
        "SELECT id, chat_kind, person_id, chat_id, first_ts, words, from_me, messages, text_hash"
        " FROM windows")}
    members: dict[int, list[int]] = {}
    for window_id, message_id in conn.execute(
            "SELECT window_id, message_id FROM window_messages ORDER BY window_id, position"):
        members.setdefault(window_id, []).append(message_id)
    authored: dict[int, set[int]] = {}             # group: person -> their messages
    for person_id, message_id in conn.execute(
            "SELECT person_id, message_id FROM person_messages WHERE chat_kind = 'group'"):
        authored.setdefault(person_id, set()).add(message_id)
    places = {m for (m,) in conn.execute(
        "SELECT pm.message_id FROM place_mentions pm"
        " JOIN place_candidates pc ON pc.name = pm.name WHERE pc.kept = 1")}
    return windows, members, authored, places


def candidate_index(windows, members, authored) -> dict[tuple[int, str], list[Window]]:
    """Every relationship's candidate windows, oldest first, in one pass over
    the windows: a direct relationship's own, or the group windows its person
    wrote in, with how many of the window's messages are theirs."""
    author_of: dict[int, list[int]] = {}           # group message -> who wrote it
    for person_id, ids in authored.items():
        for m in ids:
            author_of.setdefault(m, []).append(person_id)
    out: dict[tuple[int, str], list[Window]] = {}
    for wid, (_, w_kind, w_person, _, first_ts, words, from_me, n, _) in windows.items():
        ids = members.get(wid, [])
        if w_kind == "direct":
            out.setdefault((w_person, "direct"), []).append(
                Window(wid, first_ts, words, from_me, n - from_me, ids))
        elif w_kind == "group":
            theirs = Counter(p for m in ids for p in author_of.get(m, ()))
            for person_id, count in theirs.items():
                out.setdefault((person_id, "group"), []).append(
                    Window(wid, first_ts, words, from_me, count, ids))
    for cands in out.values():
        cands.sort(key=lambda w: (w.first_ts, w.id))
    return out


def candidates(person_id: int, kind: str, windows, members, authored) -> list[Window]:
    """One relationship's candidates (see candidate_index, which a build uses)."""
    return candidate_index(windows, members, authored).get((person_id, kind), [])


def build_selections(conn: sqlite3.Connection, *, model_id: str = model.MODEL_ID,
                     manage_transaction: bool = True) -> dict:
    """Pick K windows for every eligible relationship. Requires M3, M4 and M5.2."""
    index = Index.load(conn, model_id)
    windows, members, authored, places = _load(conn)
    by_relationship = candidate_index(windows, members, authored)
    counts: Counter = Counter()
    anchor_counts: Counter = Counter()
    spread = {"picked": [], "by_substance": []}
    if manage_transaction:
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
    try:
        drop_selections(conn)
        for stmt in SCHEMA:
            conn.execute(stmt)
        relationships = conn.execute(
            "SELECT person_id, chat_kind FROM relationships WHERE eligible = 1"
            " ORDER BY person_id, chat_kind").fetchall()
        for person_id, kind in relationships:
            cands = by_relationship.get((person_id, kind), [])
            if not cands:
                counts["no_windows"] += 1
                continue
            weeks = conn.execute(
                "SELECT week_start, messages FROM relationship_weeks"
                " WHERE person_id = ? AND chat_kind = ? ORDER BY week",
                (person_id, kind)).fetchall()
            changes = conn.execute(
                "SELECT week, week_start, last_before, first_after FROM changepoints"
                " WHERE person_id = ? AND chat_kind = ? ORDER BY week",
                (person_id, kind)).fetchall()
            groups = anchors_for(cands, weeks=weeks, changes=changes, place_messages=places)
            rel = {w.id: relevance(w) for w in cands}
            first_ts = {w.id: w.first_ts for w in cands}
            chosen = pick(groups, rel, index, first_ts, everything=[w.id for w in cands],
                          text_hashes={w.id: windows[w.id][-1] for w in cands})
            for rank, (wid, why, closest) in enumerate(chosen):
                anchors = [a for a, ids in groups.items() if wid in ids] or ["elsewhere"]
                anchor_counts.update({slot(a).split(":")[0] for a in anchors})
                conn.execute(
                    "INSERT INTO selections (person_id, chat_kind, rank, window_id, picked_for,"
                    " anchors, relevance, max_similarity) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (person_id, kind, rank, wid, why, json.dumps(anchors), rel[wid], closest))
            counts["selected"] += 1
            counts["windows"] += len(chosen)
            by_id = {w.id: w for w in cands}
            counts["exchanges"] += sum(by_id[w].exchange for w, _, _ in chosen)
            counts["short"] += len(chosen) < K
            # How much picking for novelty spread the selection out, against
            # simply taking the same number of the most substantial windows.
            ids = [w for w, _, _ in chosen]
            top = sorted({w for g in groups.values() for w in g},
                         key=lambda w: (-rel[w], first_ts[w]))[:len(ids)]
            for key, group in (("picked", ids), ("by_substance", top)):
                if len(group) > 1:
                    s = index.similarity(group, group)
                    spread[key].append(float(s[np.triu_indices(len(group), 1)].mean()))
        report = {
            "eligible": len(relationships),
            "selected": counts["selected"],
            "no_windows": counts["no_windows"],
            "windows": counts["windows"],
            "short": counts["short"],
            "exchanges": counts["exchanges"],
            "anchors": dict(anchor_counts),
            "similarity_picked": float(np.mean(spread["picked"])) if spread["picked"] else None,
            "similarity_by_substance": (float(np.mean(spread["by_substance"]))
                                        if spread["by_substance"] else None),
        }
        if manage_transaction:
            conn.execute("COMMIT")
    except BaseException:
        if manage_transaction:
            conn.execute("ROLLBACK")
        raise
    return report


def format_report(r: dict) -> str:
    lines = [
        f"relationships selected for {r['selected']:>6,}   of {r['eligible']:,} with a shape",
        f"windows picked             {r['windows']:>6,}   (up to {K} each;"
        f" {r['short']:,} relationship(s) had fewer distinct texts)",
        f"  with both of you in it   {r['exchanges']:>6,}",
    ]
    names = {"earliest": "earliest on record", "busiest": "busiest stretch",
             "change": "either side of a change", "latest": "most recent", "place": "a place",
             "elsewhere": "the rest, once those ran out"}
    for key, label in names.items():
        lines.append(f"  standing for {label:<29} {r['anchors'].get(key, 0):>4,}")
    if r["similarity_picked"] is not None:
        lines.append(f"average similarity between picks {r['similarity_picked']:.2f}"
                     f"   (vs {r['similarity_by_substance']:.2f} taking the wordiest instead)")
    if r["no_windows"]:
        lines.append(f"no windows at all           {r['no_windows']:>5,}")
    return "\n".join(lines)
