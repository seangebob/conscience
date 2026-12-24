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

## Shapes on long histories

Runtime of `conscience shape`, before and after the detector and the message lookups were rewritten, on the made-up histories of [testing.md](testing.md). Reproduce with:

    uv run python scripts/bench_shape.py

Recorded 2026-12-23 on an Apple M5, with no other heavy job running. Before it reports a row, the script checks that the old and new code wrote the same shapes, changepoints and evidence. "Old" is kept in `tests/test_shape_scaling.py`.

Python 3.13.14, arm64. Times in seconds; every row checked old == new first.

| profile | messages | weeks | relationships | changepoints | detect old | detect new | evidence old | evidence new | build old | build new | faster | weekly counts | verify |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| typical | 49,966 | 313 | 157 | 265 | 15.55 | 0.62 | 2.14 | 0.03 | 17.74 | 0.69 | 26× | 0.10 | 0.04 |
| large | 300,013 | 521 | 609 | 1,259 | 163.37 | 4.49 | 73.04 | 0.16 | 236.79 | 4.94 | 48× | 0.88 | 0.29 |
| old-mac | 19,965 | 625 | 71 | 159 | 26.08 | 0.62 | 0.54 | 0.01 | 26.67 | 0.67 | 40× | 0.07 | 0.02 |

`detect` finds the changepoints, `evidence` finds the messages either side of each, and `build` is both plus classifying and storing. `weekly counts` and `verify` are the rest of the step, with the new code only.

What changed:

- **Detector.** ruptures' PELT measured the variance of every candidate segment from its weeks, for every week. Prefix sums now give each segment's cost in constant time, and all of a week's candidates are costed in one array operation. The penalty, minimum segment and classification rules are the same.
- **Ties.** In on/off weeks, two different cuts can cost exactly the same, and ruptures keeps whichever its rounding left smaller. Prefix sums alone chose differently on 4 of 2,400 regular made-up series. Choices too close to call are therefore made on ruptures' own arithmetic. With that, 6,000 made-up series, most of them regular enough to tie, gave no difference.
- **Evidence.** The messages either side of a change took two queries each, and SQLite read every message for each query. All of them now come from one pass. Verification's weekly-count check read every message once per relationship, and now does so once.
- **Memory.** Relationships are read one at a time, not all at once.

## The message explorer (`conscience visual --messages`)

On the `large` profile of `scripts/variety.py` (300,013 messages, 400 people, 40 groups), recorded 2026-12-23 on the same Mac. Reproduce with `uv run python scripts/variety.py --profiles large`, which writes the page with `--messages`, then open `large/visual/index.html` from the folder it names.

| | |
|---|---|
| `conscience visual --messages` | 2.3 s, 399 MB peak; 61 chunk files, 35 MB in all |
| one person's 16,204 messages, first page drawn | 22 ms (only the chunks they are in are read) |
| first search of every message ("dinner", 13,610 matches) | 0.8 s, every chunk read the first time |
| a filter changed after that (from a date, yours only: 3,836) | 25 ms |
| messages drawn at once, whatever matches | at most 100 |

The page timings are from `tests/fixtures/page_harness.js`, which runs the written page in Node; `tests/test_explorer.py` holds the same work on 300,000 made-up messages to generous bounds. In Chrome, the same page opens a person's conversations with nothing logged to the console.
