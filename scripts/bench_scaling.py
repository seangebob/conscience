"""Finding 27: runtime of retrieval and of graph construction, old beside new.

    uv run python scripts/bench_scaling.py            # the recorded run: a few minutes
    uv run python scripts/bench_scaling.py --small    # seconds; the tests run this

Synthetic histories only, so everything it prints can be shown. The two paths
are benchmarked separately, each varying one size at a time:

  retrieval   window count, then eligible-relationship count: the selector's
              candidates for every relationship, and the verifier's candidate
              map for one verification pass (the old pass built it 3 times);
  graph       one busy room's posters, then its posts: co-presence edges,
              time and, in a second run under tracemalloc, peak memory.

Every case checks old and new give the same result before it is reported.
"Old" is the code as it was before finding 27, kept verbatim beside the
equivalence tests in tests/test_audit_batch_scaling.py. The old verifier
query grows with relationships × windows; past --old-verifier-limit of that
product it is reported as skipped rather than left to run for hours.
"""

import argparse
import platform
import random
import sqlite3
import sys
import time
import tracemalloc
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from conscience.graph import build  # noqa: E402
from conscience.graph.schema import SCHEMA as GRAPH_SCHEMA  # noqa: E402
from conscience.retrieve import select, verify  # noqa: E402
from conscience.retrieve.windows import SCHEMA as WINDOW_SCHEMA  # noqa: E402
from conscience.signal.frequency import SCHEMA as RELATIONSHIP_SCHEMA  # noqa: E402
from tests.test_audit_batch_scaling import (  # noqa: E402
    OLD_VERIFY_QUERY, old_candidates, old_co_present)

FULL = {
    "windows": [2_500, 5_000, 20_000, 80_000], "people": 100,          # 200 relationships
    "relationships_at": 5_000, "people_counts": [25, 400, 1_600],    # 50 … 3,200 relationships
    "posters": [10, 50, 150], "posts": 50_000,
    "posts_counts": [10_000, 200_000], "posters_at": 50,
}
SMALL = {
    "windows": [300, 1_200], "people": 20,
    "relationships_at": 600, "people_counts": [5, 60],
    "posters": [5, 20], "posts": 2_000,
    "posts_counts": [500, 4_000], "posters_at": 10,
}


def clock(work):
    start = time.perf_counter()
    out = work()
    return time.perf_counter() - start, out


# -- retrieval ---------------------------------------------------------------------------

def history(n_windows, people, seed=1):
    """Windows of five messages, half one-on-one, half in groups, each group
    message after the first two written by someone at random."""
    rng = random.Random(seed)
    windows, members, authored = {}, {}, defaultdict(set)
    for wid in range(1, n_windows + 1):
        kind = "direct" if wid % 2 else "group"
        ids = list(range(wid * 5, wid * 5 + 5))
        ts = rng.randint(0, 10**8)
        person = rng.randint(1, people) if kind == "direct" else None
        windows[wid] = (wid, kind, person, None if person else 1, ts, 20, 2, 5, "h")
        members[wid] = ids
        if kind == "group":
            for m in ids[2:]:
                authored[rng.randint(1, people)].add(m)
    return windows, members, dict(authored)


def as_tables(windows, members, authored, people):
    conn = sqlite3.connect(":memory:")
    for stmt in WINDOW_SCHEMA + RELATIONSHIP_SCHEMA:
        conn.execute(stmt.replace("REFERENCES persons(id)", "").replace("REFERENCES chats(id)", "")
                     .replace("REFERENCES windows(id)", "").replace("REFERENCES messages(id)", ""))
    # person_messages is a view over the resolve tables, which a message's id
    # reaches by primary keys; a table keyed the same way stands in, so the old
    # query gets the plan it gets on a real memory.db.
    conn.execute("CREATE TABLE person_messages (person_id INTEGER, message_id INTEGER, chat_kind TEXT,"
                 " PRIMARY KEY (message_id, person_id)) WITHOUT ROWID")
    conn.executemany("INSERT INTO relationships (person_id, chat_kind, messages, from_me, active_weeks,"
                     " eligible, direction_known) VALUES (?, ?, 50, 0, 12, 1, ?)",
                     [(p, k, 1 if k == "direct" else None) for p in range(1, people + 1)
                      for k in ("direct", "group")])
    conn.executemany("INSERT INTO windows (id, chat_kind, person_id, chat_id, conversation, first_ts,"
                     " last_ts, messages, from_me, words, text_hash) VALUES (?, ?, ?, ?, 0, ?, ?, 5, 2, 20, 'h')",
                     [(w, k, p, c, ts, ts) for w, k, p, c, ts, *_ in windows.values()])
    conn.executemany("INSERT INTO window_messages VALUES (?, ?, ?)",
                     [(w, i, m) for w, ids in members.items() for i, m in enumerate(ids)])
    conn.executemany("INSERT INTO person_messages VALUES (?, ?, 'group')",
                     [(p, m) for p, ids in authored.items() for m in ids])
    return conn


def retrieval_case(n_windows, people, old_verifier_limit):
    windows, members, authored = history(n_windows, people)
    relationships = [(p, k) for p in range(1, people + 1) for k in ("direct", "group")]
    t_old, old = clock(lambda: [old_candidates(p, k, windows, members, authored) for p, k in relationships])
    t_new, index = clock(lambda: select.candidate_index(windows, members, authored))
    assert old == [index.get(r, []) for r in relationships]
    row = {"windows": n_windows, "relationships": len(relationships),
           "select old": t_old, "select new": t_new}
    conn = as_tables(windows, members, authored, people)
    row["verify new"], new = clock(lambda: verify._candidates(conn))
    if n_windows * len(relationships) <= old_verifier_limit:
        t, rows = clock(lambda: conn.execute(OLD_VERIFY_QUERY).fetchall())
        row["verify old"] = 3 * t                      # built once per selection check
        old = defaultdict(list)
        for p, k, w, lo, hi in rows:
            old[(p, k)].append((w, lo, hi))
        assert new == old
    return row


# -- graph -------------------------------------------------------------------------------

def busy_room(posters, posts, seed=3):
    """{chat: {node: [(message_id, ts), …]}}: one room, posts spread at random."""
    rng = random.Random(seed)
    by_node = defaultdict(list)
    for message_id in range(posts):
        by_node[rng.randint(1, posters)].append((message_id, rng.randint(0, 10**8)))
    return {1: {node: sorted(rows, key=lambda r: (r[1], r[0])) for node, rows in by_node.items()}}


def graph_db():
    conn = sqlite3.connect(":memory:")
    for stmt in GRAPH_SCHEMA:
        conn.execute(stmt)
    return conn


def old_graph(posts):
    conn = graph_db()
    for edge in old_co_present(posts):          # written as the old _write_edge did
        build._insert_edge(conn, *edge[:6], edge[6])
    return conn


def new_graph(posts):
    conn = graph_db()
    real = build.group_posts
    build.group_posts = lambda *_: posts
    try:
        build._co_present_edges(conn, {}, None)
    finally:
        build.group_posts = real
    return conn


def edges(conn):
    return conn.execute("SELECT * FROM edges ORDER BY id").fetchall()


def peak(work):
    tracemalloc.start()
    try:
        work()
        return tracemalloc.get_traced_memory()[1] / 1e6
    finally:
        tracemalloc.stop()


def graph_case(posters, posts):
    room = busy_room(posters, posts)
    t_old, old = clock(lambda: old_graph(room))
    t_new, new = clock(lambda: new_graph(room))
    assert edges(old) == edges(new)
    return {"posters": posters, "posts": posts, "pairs": len(edges(new)),
            "old s": t_old, "new s": t_new,
            "old MB": peak(lambda: old_graph(room)), "new MB": peak(lambda: new_graph(room))}


# -- report ------------------------------------------------------------------------------

def table(rows, columns, out):
    def cell(v):
        if v is None:
            return "skipped"
        return f"{v:,}" if isinstance(v, int) else f"{v:.3f}" if v < 10 else f"{v:.1f}"
    print("| " + " | ".join(columns) + " |", file=out)
    print("|" + "---|" * len(columns), file=out)
    for row in rows:
        print("| " + " | ".join(cell(row.get(c)) for c in columns) + " |", file=out)
    print(file=out)


def main(argv=None, out=sys.stdout) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--small", action="store_true", help="tiny sizes: a check that it runs")
    parser.add_argument("--old-verifier-limit", type=int, default=100_000_000,
                        help="time the old verifier query only up to windows × relationships")
    args = parser.parse_args(argv)
    sizes = SMALL if args.small else FULL

    print(f"Python {platform.python_version()}, {platform.machine()}, SQLite {sqlite3.sqlite_version}."
          " Times in seconds; every row checked old == new first.\n", file=out)
    print("## Retrieval: window count (200 relationships)\n" if not args.small
          else "## Retrieval: window count\n", file=out)
    columns = ["windows", "relationships", "select old", "select new", "verify old", "verify new"]
    table([retrieval_case(w, sizes["people"], args.old_verifier_limit) for w in sizes["windows"]],
          columns, out)
    print(f"## Retrieval: relationship count ({sizes['relationships_at']:,} windows)\n", file=out)
    table([retrieval_case(sizes["relationships_at"], p, args.old_verifier_limit)
           for p in sizes["people_counts"]], columns, out)
    print("`select`: candidates for every eligible relationship (old: a scan of every window per"
          " relationship; new: one index). `verify`: the candidate map for one verification pass"
          " (old: a correlated subquery, built by each of the 3 selection checks; new: one join,"
          " built once).\n", file=out)

    columns = ["posters", "posts", "pairs", "old s", "new s", "old MB", "new MB"]
    print(f"## Graph: posters in one room ({sizes['posts']:,} posts)\n", file=out)
    table([graph_case(m, sizes["posts"]) for m in sizes["posters"]], columns, out)
    print(f"## Graph: posts in one room ({sizes['posters_at']} posters)\n", file=out)
    table([graph_case(sizes["posters_at"], n) for n in sizes["posts_counts"]], columns, out)
    print("Co-presence edges for one room. MB is peak memory traced while building, measured in a"
          " separate run from the time.", file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
