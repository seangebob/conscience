"""Finding 27: the faster paths give exactly what the slower ones did.

Each test runs a copy of the code as it was beside the code as it is, on
randomized inputs that include the awkward cases (a message listed twice,
people in many rooms, rooms only you posted in), and compares everything.
"""

import json
import random
import sqlite3
import tracemalloc
from collections import defaultdict

import pytest

from conscience.graph import build
from conscience.graph.schema import EVIDENCE_SAMPLE, SCHEMA
from conscience.retrieve import select, verify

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


# -- graph: co-presence without a copy of the room per pair ---------------------------

def old_evidence(rows, witnesses=()):
    """_write_edge's sampling before finding 27."""
    ids = [message_id for message_id, _ in rows]
    if len(ids) <= EVIDENCE_SAMPLE:
        return ids
    kept = set(witnesses) | set(build.sample(ids, EVIDENCE_SAMPLE - len(witnesses)))
    return [mid for mid in ids if mid in kept]


def old_co_present(posts):
    """_co_present_edges before finding 27: every pair's posts copied, then sorted."""
    pairs, witnesses = defaultdict(list), {}
    for by_node in posts.values():
        present = sorted(by_node)
        for i, a in enumerate(present):
            for b in present[i + 1:]:
                pairs[(a, b)].extend(by_node[a] + by_node[b])
                witnesses.setdefault((a, b), [by_node[a][0][0], by_node[b][0][0]])
    out = []
    for (a, b), rows in pairs.items():
        rows = sorted(rows, key=lambda r: (r[1], r[0]))
        out.append((a, b, "co_present", len(rows), min(t for _, t in rows),
                    max(t for _, t in rows), old_evidence(rows, witnesses[(a, b)]), len(rows)))
    return out


def random_rooms(rng, rooms=12, people=30, repeat=False):
    """{chat: {node: [(message_id, ts), …]}}, each list in (ts, id) order, as
    group_posts gives them. With `repeat`, some messages are listed twice."""
    posts, next_id = {}, iter(range(1, 10**9))
    for chat in rng.sample(range(1, 1000), rooms):
        by_node = {}
        for node in rng.sample(range(1, people + 1), rng.randint(1, min(people, 18))):
            rows = []
            for _ in range(rng.choice([1, 2, 5, 40, 300])):
                rows.append((next(next_id), rng.randint(0, 5000)))       # equal times on purpose
                if repeat and rng.random() < 0.1:
                    rows.append(rows[-1])
            by_node[node] = sorted(rows, key=lambda r: (r[1], r[0]))
        posts[chat] = by_node
    return posts


def edges_built(posts, monkeypatch):
    conn = sqlite3.connect(":memory:")
    for stmt in SCHEMA:
        conn.execute(stmt)
    monkeypatch.setattr(build, "group_posts", lambda conn, nodes, self_node: posts)
    written = build._co_present_edges(conn, {}, None)
    rows = [(a, b, t, w, lo, hi, json.loads(ev), n) for a, b, t, w, lo, hi, ev, n in conn.execute(
        "SELECT source_id, target_id, type, weight, first_ts, last_ts, evidence, evidence_count"
        " FROM edges ORDER BY id")]
    return written, rows


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("repeat", [False, True], ids=["unique", "listed-twice"])
def test_co_presence_matches_every_pair_copied(seed, repeat, monkeypatch):
    posts = random_rooms(random.Random(seed), repeat=repeat)
    expected = old_co_present(posts)
    written, rows = edges_built(posts, monkeypatch)
    assert written == len(expected)
    assert rows == [tuple(e) for e in expected]                    # same edges, same order
    assert any(len(e[6]) == EVIDENCE_SAMPLE for e in expected)      # sampling was exercised


@pytest.mark.parametrize("seed", SEEDS)
def test_co_presence_does_not_lean_on_lists_arriving_sorted(seed, monkeypatch):
    """The old code sorted each pair itself, so a list out of order was fine."""
    rng = random.Random(seed)
    posts = random_rooms(rng, repeat=True)
    for by_node in posts.values():
        for rows in by_node.values():
            rng.shuffle(rows)
    assert edges_built(posts, monkeypatch)[1] == [tuple(e) for e in old_co_present(posts)]


def test_small_rooms_cite_everything_and_a_lone_poster_makes_no_edge(monkeypatch):
    posts = {1: {5: [(10, 3), (11, 4)], 6: [(12, 1)]}, 2: {7: [(13, 2)]}}
    written, rows = edges_built(posts, monkeypatch)
    assert written == 1 and rows == [(5, 6, "co_present", 3, 1, 4, [12, 10, 11], 3)]
    assert rows == [tuple(e) for e in old_co_present(posts)]


def peak_memory(make):
    tracemalloc.start()
    try:
        made = make()
        return tracemalloc.get_traced_memory()[1], made
    finally:
        tracemalloc.stop()


def busy_room(posters, posts=12_000):
    return {7: {node: [(node * 100_000 + i, i) for i in range(posts // posters)]
                for node in range(1, posters + 1)}}


def test_a_pair_is_never_given_its_own_copy_of_the_room(monkeypatch):
    """The point of the change: what a pair holds is its rooms, not their posts.
    The old way held a copy of the room per pair, all at once, so the same posts
    among four times the posters took several times the memory; now they don't."""
    peaks = {}
    for posters in (10, 40):
        room = busy_room(posters)
        peaks["old", posters], old = peak_memory(lambda: old_co_present(room))
        peaks["new", posters], (_, new) = peak_memory(lambda: edges_built(room, monkeypatch))
        assert new == [tuple(e) for e in old]
    assert peaks["old", 40] > 3 * peaks["old", 10]          # what the test would catch
    assert peaks["new", 40] < 1.5 * peaks["new", 10]


def test_the_benchmark_runs_and_reports_both_paths():
    """scripts/bench_scaling.py, at sizes that take seconds: each row checks old == new."""
    import io
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    try:
        import bench_scaling
    finally:
        sys.path.pop(0)
    out = io.StringIO()
    assert bench_scaling.main(["--small"], out=out) == 0
    report = out.getvalue()
    for heading in ("## Retrieval: window count", "## Retrieval: relationship count",
                    "## Graph: posters in one room", "## Graph: posts in one room"):
        assert heading in report
    assert "skipped" not in report
