"""Finding 27: the faster paths give exactly what the slower ones did.

Each test runs a copy of the code as it was beside the code as it is, on
randomized inputs that include the awkward cases (a message listed twice,
people in many rooms, rooms only you posted in), and compares everything.
"""

import random
import sqlite3
from collections import defaultdict

import pytest

from memgraph.retrieve import select, verify

SEEDS = range(12)


# -- retrieval: one index instead of a scan per relationship ---------------------------

def old_candidates(person_id, kind, windows, members, authored):
    """select.candidates before finding 27: a pass over every window per call."""
    out = []
    mine = authored.get(person_id, set())
    for wid, (_, w_kind, w_person, _, first_ts, words, from_me, n, _) in windows.items():
        if w_kind != kind:
            continue
        ids = members.get(wid, [])
        if kind == "direct":
            if w_person != person_id:
                continue
            theirs = n - from_me
        else:
            theirs = sum(m in mine for m in ids)
            if not theirs:
                continue
        out.append(select.Window(wid, first_ts, words, from_me, theirs, ids))
    out.sort(key=lambda w: (w.first_ts, w.id))
    return out


def random_windows(rng, n_windows=300, people=25):
    windows, members, authored = {}, {}, defaultdict(set)
    ids = iter(rng.sample(range(1, 100_000), n_windows * 6))
    for wid in rng.sample(range(1, 10_000), n_windows):
        kind = rng.choice(["direct", "group"])
        n = rng.randint(1, 5)
        msgs = [next(ids) for _ in range(n)]
        from_me = rng.randint(0, n)
        person = rng.randint(1, people) if kind == "direct" else None
        first_ts = rng.choice([1000, 2000, 3000]) + rng.randint(0, 50)   # ties on purpose
        windows[wid] = (wid, kind, person, None, first_ts, rng.randint(0, 40), from_me, n, "h")
        members[wid] = msgs
        if kind == "group":
            for m in msgs[from_me:]:
                authored[rng.randint(1, people)].add(m)
    return windows, members, dict(authored), people


def as_rows(windows):
    return [(w.id, w.first_ts, w.words, w.from_me, w.theirs, w.message_ids) for w in windows]


@pytest.mark.parametrize("seed", SEEDS)
def test_the_candidate_index_matches_the_scan_per_relationship(seed):
    windows, members, authored, people = random_windows(random.Random(seed))
    index = select.candidate_index(windows, members, authored)
    for person in range(0, people + 2):                 # including people with nothing
        for kind in ("direct", "group"):
            expected = as_rows(old_candidates(person, kind, windows, members, authored))
            assert as_rows(index.get((person, kind), [])) == expected
            assert as_rows(select.candidates(person, kind, windows, members, authored)) == expected


OLD_VERIFY_QUERY = """
    SELECT r.person_id, r.chat_kind, w.id, w.first_ts, w.last_ts
    FROM relationships r JOIN windows w
      ON w.chat_kind = r.chat_kind AND (
         (r.chat_kind = 'direct' AND w.person_id = r.person_id) OR
         (r.chat_kind = 'group' AND EXISTS (
            SELECT 1 FROM window_messages wm JOIN person_messages pm
              ON pm.message_id = wm.message_id AND pm.chat_kind = 'group'
            WHERE wm.window_id = w.id AND pm.person_id = r.person_id)))
    WHERE r.eligible = 1 ORDER BY r.person_id, r.chat_kind, w.first_ts, w.id"""


@pytest.mark.parametrize("seed", SEEDS)
def test_the_verifier_finds_the_same_candidates_in_one_pass(seed):
    rng = random.Random(seed)
    windows, members, authored, people = random_windows(rng)
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
        CREATE TABLE relationships (person_id, chat_kind, eligible);
        CREATE TABLE windows (id, chat_kind, person_id, first_ts, last_ts);
        CREATE TABLE window_messages (window_id, position, message_id);
        CREATE TABLE person_messages (person_id, message_id, chat_kind);""")
    conn.executemany("INSERT INTO relationships VALUES (?, ?, ?)",
                     [(p, k, rng.choice([0, 1, 1])) for p in range(1, people + 1)
                      for k in ("direct", "group")])
    conn.executemany("INSERT INTO windows VALUES (?, ?, ?, ?, ?)",
                     [(w, k, p, ts, ts + 99) for w, k, p, _, ts, *_ in windows.values()])
    conn.executemany("INSERT INTO window_messages VALUES (?, ?, ?)",
                     [(w, i, m) for w, ms in members.items() for i, m in enumerate(ms)])
    conn.executemany("INSERT INTO person_messages VALUES (?, ?, 'group')",
                     [(p, m) for p, ms in authored.items() for m in ms])
    # A direct message in a group window's list must not count as writing in it.
    some = next(m for ms in members.values() for m in ms)
    conn.execute("INSERT INTO person_messages VALUES (?, ?, 'direct')", (people, some))
    old = defaultdict(list)
    for p, k, w, lo, hi in conn.execute(OLD_VERIFY_QUERY):
        old[(p, k)].append((w, lo, hi))
    assert verify._candidates(conn) == old


def test_a_verification_pass_builds_the_candidates_once(monkeypatch):
    built = []
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
        CREATE TABLE windows (id); CREATE TABLE embedding_cache (x); CREATE TABLE selections (x);""")
    monkeypatch.setattr(verify, "INVARIANTS", [])
    monkeypatch.setattr(verify, "check_every_window_has_a_vector", lambda *a: None)
    seen = []
    monkeypatch.setattr(verify, "SELECTION_INVARIANTS",
                        [lambda conn, cands: seen.append(cands)] * 3)
    monkeypatch.setattr(verify, "REVIEWS", [])
    monkeypatch.setattr(verify, "_candidates", lambda conn: built.append(1) or {"built": True})
    verify.run_checks(conn)
    assert len(built) == 1 and seen == [{"built": True}] * 3
