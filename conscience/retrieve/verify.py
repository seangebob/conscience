"""M5: check the windows, their vectors, and what was picked from them.

Same split as M2.8, M3.4 and M4.3: an invariant is a fact the data must
satisfy, a review is a judgement call for the owner. Counts only.

Each check works from the messages themselves rather than from the table it
is checking — M4 learned that the hard way, when a check read the span it
verified out of the table it was verifying. Whether the picked windows are the
ones worth narrating is not in this file: only the owner can judge that
(`conscience retrieve --person NAME`).
"""

import json
import sqlite3
from collections import defaultdict

import numpy as np

from conscience.graph.verify import report  # noqa: F401  (one printer for M3–M5)
from conscience.resolve.verify import Finding, _q
from conscience.retrieve import model
from conscience.retrieve.embed import from_blob, usable  # noqa: F401  (from_blob: other checks)
from conscience.retrieve.select import BUSIEST_WEEKS, EARLIEST, LATEST
from conscience.retrieve.windows import SESSION_GAP, text_hash, window_text
from conscience.signal.frequency import WEEK

THIN = 0.3   # mean substance below which a selection is mostly lone messages


def _has(conn, name: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone())


# --- the windows ---------------------------------------------------------------

def check_every_message_is_in_one_window(conn) -> Finding:
    """Every message with text in a conversation that can be narrated — a known room,
    or a direct one with a real person — is in a window. Exactly one is enforced
    by the schema; this counts them against the messages, not the windows."""
    expected = _q(conn, """SELECT count(*) FROM messages m
        WHERE m.text IS NOT NULL AND m.text != '' AND (
          (m.chat_kind = 'group' AND m.chat_id IS NOT NULL) OR (m.chat_kind = 'direct' AND EXISTS (
            SELECT 1 FROM person_messages pm JOIN persons p ON p.id = pm.person_id
            WHERE pm.message_id = m.id AND p.kind = 'person' AND p.is_self = 0)))""")
    windowed = _q(conn, "SELECT count(*) FROM window_messages")
    stray = _q(conn, """SELECT count(*) FROM window_messages wm JOIN messages m
        ON m.id = wm.message_id WHERE m.text IS NULL OR m.text = ''""")
    ok = expected == windowed and not stray
    return Finding("every message is in a window", ok,
                   f"{windowed:,} messages in windows" if ok else
                   f"{windowed:,} windowed, {expected:,} expected, {stray:,} without text",
                   "Re-run `conscience retrieve`")


def check_windows_hold_one_conversation(conn) -> Finding:
    """In order, in one stream, with no silence inside longer than ends a
    conversation — and the counts on each window agree with its messages."""
    broken = _q(conn, f"""SELECT count(DISTINCT window_id) FROM (
        SELECT wm.window_id, w.chat_kind, w.person_id, w.chat_id, m.chat_kind AS m_kind,
               m.chat_id AS m_chat, m.ts_unix - lag(m.ts_unix) OVER (
                   PARTITION BY wm.window_id ORDER BY wm.position) AS gap,
               (SELECT pm.person_id FROM person_messages pm
                 WHERE pm.message_id = m.id AND pm.chat_kind = 'direct') AS m_person
        FROM window_messages wm JOIN windows w ON w.id = wm.window_id
        JOIN messages m ON m.id = wm.message_id)
        WHERE m_kind != chat_kind OR gap < 0 OR gap > {SESSION_GAP}
           OR (chat_kind = 'direct' AND m_person IS NOT person_id)
           OR (chat_kind = 'group' AND m_chat IS NOT chat_id)""")
    miscounted = _q(conn, """SELECT count(*) FROM windows w JOIN (
        SELECT wm.window_id, count(*) n, sum(m.is_from_me) mine,
               min(m.ts_unix) lo, max(m.ts_unix) hi
        FROM window_messages wm JOIN messages m ON m.id = wm.message_id
        GROUP BY wm.window_id) s ON s.window_id = w.id
        WHERE s.n != w.messages OR s.mine != w.from_me OR s.lo != w.first_ts
           OR s.hi != w.last_ts""")
    ok = not broken and not miscounted
    return Finding("each window is one conversation, in order", ok,
                   "all of them" if ok else
                   f"{broken:,} crossing a conversation, {miscounted:,} miscounted",
                   "Re-run `conscience retrieve`")


def check_window_text_is_current(conn) -> Finding:
    """A window's hash is the hash of its messages' text as it stands now, so
    the vector found under that hash is a vector of this text."""
    parts: dict[int, list[str]] = defaultdict(list)
    stored = {}
    for wid, digest, text in conn.execute(
        "SELECT w.id, w.text_hash, m.text FROM windows w"
        " JOIN window_messages wm ON wm.window_id = w.id"
        " JOIN messages m ON m.id = wm.message_id ORDER BY w.id, wm.position"
    ):
        parts[wid].append(text)
        stored[wid] = digest
    stale = sum(text_hash(window_text(parts[w])) != stored[w] for w in stored)
    return Finding("window hashes match their text", not stale,
                   f"all {len(stored):,}" if not stale else f"{stale:,} stale",
                   "Re-run `conscience retrieve`")


def check_every_window_has_a_vector(conn, model_id: str, dim: int) -> Finding:
    missing = conn.execute(
        "SELECT count(*) FROM windows w WHERE NOT EXISTS (SELECT 1 FROM embedding_cache c"
        " WHERE c.model = ? AND c.text_hash = w.text_hash)", (model_id,)).fetchone()[0]
    bad = sum(not usable(blob, dim) for (blob,) in conn.execute(
        "SELECT c.vector FROM embedding_cache c WHERE c.model = ?"
        " AND c.text_hash IN (SELECT text_hash FROM windows)", (model_id,)))
    ok = not missing and not bad
    return Finding("every window has a vector from the pinned model", ok,
                   f"{model_id}, all unit length" if ok else
                   f"{missing:,} missing, {bad:,} of the wrong size, not finite, or not"
                   " unit length",
                   "Re-run `conscience retrieve`, which embeds what is missing")


# --- the selections --------------------------------------------------------------

def _candidates(conn) -> dict[tuple[int, str], list[tuple]]:
    """Each eligible relationship's windows, oldest first: (id, first_ts, last_ts).

    Read from the messages in one pass — who wrote into each group window,
    gathered once rather than asked of every window for every relationship —
    and built here rather than taken from the selector, so a selector bug
    cannot vouch for itself. run_checks builds it once for all three checks.
    """
    out: dict[tuple[int, str], list[tuple]] = defaultdict(list)
    for pid, kind, wid, first_ts, last_ts in conn.execute("""
        SELECT r.person_id, r.chat_kind, w.id, w.first_ts, w.last_ts
        FROM relationships r JOIN windows w
          ON w.chat_kind = 'direct' AND w.person_id = r.person_id
        WHERE r.eligible = 1 AND r.chat_kind = 'direct'
        UNION ALL
        SELECT r.person_id, r.chat_kind, w.id, w.first_ts, w.last_ts
        FROM (SELECT DISTINCT wm.window_id, pm.person_id
              FROM window_messages wm JOIN person_messages pm
                ON pm.message_id = wm.message_id AND pm.chat_kind = 'group') wrote
        JOIN relationships r
          ON r.person_id = wrote.person_id AND r.chat_kind = 'group' AND r.eligible = 1
        JOIN windows w ON w.id = wrote.window_id AND w.chat_kind = 'group'
        ORDER BY 1, 2, 4, 3"""):
        out[(pid, kind)].append((wid, first_ts, last_ts))
    return out


def check_every_relationship_has_a_selection(conn, cands=None) -> Finding:
    cands = _candidates(conn) if cands is None else cands
    selected = {(p, k) for p, k in conn.execute(
        "SELECT DISTINCT person_id, chat_kind FROM selections")}
    unselected = sum(1 for key, ws in cands.items() if ws and key not in selected)
    stray = _q(conn, """SELECT count(DISTINCT s.person_id || s.chat_kind) FROM selections s
        JOIN relationships r USING (person_id, chat_kind) WHERE r.eligible = 0""")
    ok = not unselected and not stray
    return Finding("every relationship with a shape has a selection", ok,
                   f"{len(selected):,} selected" if ok else
                   f"{unselected:,} without one, {stray:,} beyond the gate",
                   "Re-run `conscience retrieve`")


def check_selected_windows_belong(conn, cands=None) -> Finding:
    cands = _candidates(conn) if cands is None else cands
    owned = {key: {w for w, _, _ in ws} for key, ws in cands.items()}
    foreign = sum(wid not in owned.get((p, k), set()) for p, k, wid in conn.execute(
        "SELECT person_id, chat_kind, window_id FROM selections"))
    duplicated = _q(conn, """SELECT count(*) FROM (SELECT s.person_id, s.chat_kind, w.text_hash
        FROM selections s JOIN windows w ON w.id = s.window_id
        GROUP BY 1, 2, 3 HAVING count(*) > 1)""")
    ok = not foreign and not duplicated
    return Finding("picked windows belong to their relationship, once each", ok,
                   "all of them" if ok else
                   f"{foreign:,} from another relationship, {duplicated:,} picked twice",
                   "A window from the wrong conversation would put words in someone's mouth")


def _busiest(weeks: list[tuple[int, int]]) -> tuple[int, int] | None:
    counts = np.array([n for _, n in weeks])
    if not counts.any():
        return None
    span = min(BUSIEST_WEEKS, len(counts))
    totals = np.convolve(counts, np.ones(span, dtype=int), mode="valid")
    start = int(np.argmax(totals))                 # the first of equal maxima
    return weeks[start][0], weeks[start][0] + span * WEEK


def check_every_label_is_true(conn, cands=None) -> Finding:
    """Each moment a window is said to stand for, checked against the source:
    the earliest are the earliest, a window before a change starts before it,
    a place window holds a place, and so on."""
    cands = _candidates(conn) if cands is None else cands
    places = {m for (m,) in conn.execute(
        "SELECT pm.message_id FROM place_mentions pm JOIN place_candidates pc"
        " ON pc.name = pm.name WHERE pc.kept = 1")}
    members: dict[int, set[int]] = defaultdict(set)
    for wid, mid in conn.execute("SELECT window_id, message_id FROM window_messages"):
        members[wid].add(mid)
    changes = {(p, k, w): start for p, k, w, start in conn.execute(
        "SELECT person_id, chat_kind, week, week_start FROM changepoints")}
    weeks: dict[tuple[int, str], list[tuple[int, int]]] = defaultdict(list)
    for p, k, start, n in conn.execute(
            "SELECT person_id, chat_kind, week_start, messages FROM relationship_weeks"
            " ORDER BY person_id, chat_kind, week"):
        weeks[(p, k)].append((start, n))

    false = 0
    labels = 0
    for p, k, wid, anchors in conn.execute(
            "SELECT person_id, chat_kind, window_id, anchors FROM selections"):
        ws = cands.get((p, k), [])
        ids = [w for w, _, _ in ws]
        span = {w: (lo, hi) for w, lo, hi in ws}
        for anchor in json.loads(anchors):
            labels += 1
            if anchor == "earliest":
                true = wid in ids[:EARLIEST]
            elif anchor == "latest":
                true = wid in ids[-LATEST:]
            elif anchor == "place":
                true = bool(members[wid] & places)
            elif anchor == "busiest":
                stretch = _busiest(weeks[(p, k)])
                true = (stretch is not None and wid in span
                        and stretch[0] <= span[wid][0] < stretch[1])
            elif anchor.startswith("change:"):
                _, week, side = anchor.split(":")
                start = changes.get((p, k, int(week)))
                true = start is not None and wid in span and (
                    span[wid][0] < start if side == "before" else span[wid][1] >= start)
            elif anchor == "elsewhere":
                true = wid in span        # anywhere in the relationship is true of it
            else:
                true = False
            false += not true
    return Finding("every window is what it is labelled", not false,
                   f"all {labels:,} labels hold" if not false else f"{false:,} of {labels:,} false",
                   "A window labelled with a moment it does not come from misleads the narrator")


# --- reviews -------------------------------------------------------------------

def review_thin_selections(conn) -> Finding:
    thin = _q(conn, f"""SELECT count(*) FROM (SELECT avg(relevance) r FROM selections
        GROUP BY person_id, chat_kind) WHERE r < {THIN}""")
    return Finding("selections made mostly of lone messages", not thin,
                   "none" if not thin else f"{thin:,} relationship(s)",
                   "Their conversations may be mostly one-line; worth a look with --person",
                   advisory=True)


INVARIANTS = [check_every_message_is_in_one_window, check_windows_hold_one_conversation,
              check_window_text_is_current]
SELECTION_INVARIANTS = [check_every_relationship_has_a_selection,
                        check_selected_windows_belong, check_every_label_is_true]
REVIEWS = [review_thin_selections]


def run_checks(conn: sqlite3.Connection, *, model_id: str = model.MODEL_ID,
               dim: int = model.DIM) -> list[Finding]:
    if not _has(conn, "windows"):
        return [Finding("conversation windows built", False, "not built yet",
                        "Run `uv run python -m conscience retrieve`", advisory=True)]
    findings = [check(conn) for check in INVARIANTS]
    if not _has(conn, "embedding_cache"):
        findings.append(Finding("every window has a vector from the pinned model", False,
                                "nothing embedded yet", "Run `conscience retrieve`"))
        return findings
    findings.append(check_every_window_has_a_vector(conn, model_id, dim))
    if not _has(conn, "selections"):
        findings.append(Finding("windows selected", False, "not selected yet",
                                "Run `uv run python -m conscience retrieve`", advisory=True))
        return findings
    cands = _candidates(conn)                     # once, for every selection check
    return (findings + [check(conn, cands) for check in SELECTION_INVARIANTS]
            + [check(conn) for check in REVIEWS])
