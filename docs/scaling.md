# Scaling benchmark (audit finding 27)

Runtime of retrieval and of graph construction, before and after finding 27, on synthetic histories. Reproduce with:

    uv run python scripts/bench_scaling.py

Recorded 2026-12-04 on an Apple M5. The script varies one size at a time. Before it reports a row, it checks that the old and new code give identical results. "Old" is the pre-change code, kept verbatim in `tests/test_audit_batch_scaling.py`. For the verifier, the stand-in for the `person_messages` view is keyed so that the old query gets the plan it gets on a real `memory.db`: a primary-key lookup per window message.

On the owner's history (4,641 windows, 25 eligible relationships, 8 rooms, 194 co-present pairs) both versions take about 2.4 s for a graph build. The gains matter as a history grows.

Python 3.14.6, arm64, SQLite 3.50.4. Times in seconds; every row checked old == new first.

## Retrieval: window count (200 relationships)

| windows | relationships | select old | select new | verify old | verify new |
|---|---|---|---|---|---|
| 2,500 | 200 | 0.042 | 0.002 | 0.526 | 0.004 |
| 5,000 | 200 | 0.088 | 0.006 | 1.140 | 0.010 |
| 20,000 | 200 | 0.359 | 0.022 | 5.262 | 0.039 |
| 80,000 | 200 | 1.454 | 0.143 | 28.0 | 0.179 |

## Retrieval: relationship count (5,000 windows)

| windows | relationships | select old | select new | verify old | verify new |
|---|---|---|---|---|---|
| 5,000 | 50 | 0.023 | 0.010 | 0.291 | 0.009 |
| 5,000 | 800 | 0.342 | 0.005 | 4.488 | 0.010 |
| 5,000 | 3,200 | 1.344 | 0.005 | 17.9 | 0.010 |

`select`: candidates for every eligible relationship (old: a scan of every window per relationship; new: one index). `verify`: the candidate map for one verification pass (old: a correlated subquery, built by each of the 3 selection checks; new: one join, built once).

## Graph: posters in one room (50,000 posts)

| posters | posts | pairs | old s | new s | old MB | new MB |
|---|---|---|---|---|---|---|
| 10 | 50,000 | 45 | 0.057 | 0.021 | 4.505 | 4.833 |
| 50 | 50,000 | 1,225 | 0.279 | 0.058 | 20.4 | 4.702 |
| 150 | 50,000 | 11,175 | 0.914 | 0.211 | 68.2 | 5.963 |

## Graph: posts in one room (50 posters)

| posters | posts | pairs | old s | new s | old MB | new MB |
|---|---|---|---|---|---|---|
| 50 | 10,000 | 1,225 | 0.061 | 0.021 | 4.611 | 0.824 |
| 50 | 200,000 | 1,225 | 1.338 | 0.232 | 79.9 | 19.1 |

Co-presence edges for one room. MB is peak memory traced while building, measured in a separate run from the time.
