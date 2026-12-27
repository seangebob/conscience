# Structure

Where everything lives. For how the pieces fit together, see [architecture.md](architecture.md); for why each file works as it does, and its thresholds, [design.md](design.md).

## Two places on disk

```
~/Library/Application Support/conscience/    personal data: owner-only, never cloud-synced
├── snapshots/
│   ├── chat.db                            read-only copy of ~/Library/Messages/chat.db
│   ├── contacts/*.abcddb                  read-only copies of the Contacts databases
│   └── manifest.json                      row counts, source times, chat.db's sha256
├── memory.db                              everything derived (M1–M7)
├── overrides.toml                         your corrections to M2 (merges, names, services)
├── places.toml                            which place a name means, where you have said
├── review.md                              written by scripts/review_run.py; holds message text
├── report-STEP.log                        a step that failed in `conscience report`; may hold names
└── visual/                                conscience visual's page: holds message text
    └── messages*.js                       every message, only with `conscience visual --messages`

~/Library/Caches/conscience/                 nothing personal
├── models/                                the embedding model, fetched once
├── places/                                the list of the world's places, fetched once
├── planted-judgements.db                  the judge's answers about the planted sentences
└── netlog/                                each scripts/netlog.py run: the run's connections only
```

`CONSCIENCE_DATA_DIR` moves the data folder. The demo uses its own, `~/Library/Application Support/conscience-demo`, marked with a `DEMO` file.

## The repo

```
conscience/
├── __main__.py          the CLI: one subcommand per stage, all under the network guard
├── db.py                data paths, read-only snapshot access, the cloud-sync refusal
├── derived.py           every derived table, in teardown order
├── doctor.py            preflight: disk access, snapshot present and current, models ready
├── failures.py          every failure a user can meet: one message, one fix (docs/troubleshooting.md)
├── netguard.py          blocks every non-loopback connection and DNS lookup
├── start.py             `conscience start`: access, the copy, each step not current, the page
├── report.py            `conscience report`: a counts-only report a tester can send
│
├── sources/             M1, Apple-specific reading
│   ├── base.py              the contract any message source implements
│   ├── imessage.py          chat.db queries, both date encodings, chat inference, tapbacks
│   └── attributed_body.py   typedstream decoder, with a byte-level fallback
├── ingest/pipeline.py   M1, source-neutral writer into memory.db
│
├── resolve/             M2, handles to people
│   ├── handles.py           normalize and classify (phone, email, short code, …)
│   ├── contacts.py          read the Contacts snapshots
│   ├── people.py            one person per human; you are one person
│   ├── suggest.py           merge suggestions, never automatic
│   ├── overrides.py         apply overrides.toml
│   ├── state.py             fingerprints of what resolution consumed
│   └── verify.py
│
├── graph/               M3, nodes and evidence-bearing edges
│   ├── schema.py            tables and the rules that keep the graph honest
│   ├── build.py             people and edges
│   ├── ner.py               places, found with spaCy and filtered hard
│   ├── gazetteer.py         the pinned list of the world's places, and its reader
│   ├── locate.py            where each place is, or why that isn't known
│   ├── choose.py            which place a name means, when the evidence is clear
│   ├── ask.py               asks you which place a name means (text)
│   ├── choices.py           your answers, kept in places.toml
│   └── verify.py
│
├── signal/              M4, how each relationship's pace changed
│   ├── frequency.py         weekly counts, zero-filled
│   ├── changepoints.py      the detector and the five shapes
│   ├── shapes.py            run it over every relationship
│   ├── display.py           owner-run views (names)
│   └── verify.py
│
├── retrieve/            M5, the messages worth narrating
│   ├── windows.py           conversations cut into windows
│   ├── model.py             which embedding model, pinned
│   ├── wordpiece.py         its tokenizer
│   ├── embed.py             ONNX on the CPU, cached by text
│   ├── index.py             every vector in one matrix
│   ├── select.py            8 picks per relationship
│   ├── run.py               all three, the last picks kept until new ones are complete
│   ├── display.py           owner-run view (messages)
│   └── verify.py
│
├── narrate/             M6, cited narration by the local model
│   ├── llm.py               the pinned model, on loopback only
│   ├── prompt.py            numbered, dated messages in
│   ├── parse.py             only cited sentences out
│   ├── generate.py          ask, parse, retry, store
│   ├── display.py           owner-run view (what it wrote)
│   └── verify.py
│
├── ground/              M7, is each sentence shown by what it cites?
│   ├── evidence.py          each sentence with its cited messages, as the prompt showed them
│   ├── checks.py            tier 1, verdicts, the report
│   ├── judge.py             tier 2, a versioned yes/no question, answers cached
│   ├── gold.py              your labels: --label and --labelled
│   ├── calibrate.py         fit on half your labels, score on the other half
│   ├── trial.py             other ways of asking the judge
│   ├── display.py           owner-run view (--examples)
│   └── verify.py
│
├── messages.py          one person's messages, filtered: the rules scripts/messages.py and the page share
│
├── visual/              M8, the page
│   ├── export.py            memory.db to one JSON object: activity per week, narrations with citations
│   ├── explore.py           every message, by conversation, in chunks: the explorer (--messages only)
│   └── page/                index.html, style.css, view.js (globe or graph), app.js (graph and timeline),
│                            explore.js (messages),
│                            globe.js, globe.css, earth.js (the globe), places.js, places.css (the places
│                            on it), flight.* (from globe to graph), resize.* (the panel's width), dock.* (the globe
│                            beside the graph): opened from disk, nothing fetched
│
└── demo/                made-up data: no one's messages
    ├── chatdb.py            writes chat.db files with the real schema
    ├── contactsdb.py        writes Contacts databases
    ├── blobs.py             writes attributedBody blobs in the real byte layout
    ├── variety.py           made-up histories of many shapes and sizes, from settings
    ├── history.py           three years of texts with six made-up people
    └── planted.py           true and false sentences planted on its scenes

scripts/
├── snapshot.sh          copy chat.db and Contacts, read-only, with a manifest
├── fetch_model.py       downloads the embedding model once, hash-checked
├── fetch_places.py      downloads the place list once, hash-checked
├── build_places.py      makes a new place list from GeoNames' files; only for a release
├── demo.py              build the demo history and run every step on it
├── variety.py           run every step on each of variety.py's made-up histories
├── planted.py           score the checker on the planted sentences
├── netlog.py            the operating system's log of a run's connections: must show none outside
├── offline_demo.sh      the wifi-off run, ready to screen-record: offline check, demo, page
├── judge_trial.py       compare ways of asking the judge against your labels
├── bench_scaling.py     retrieval and graph runtime, old beside new, on synthetic histories
├── bench_shape.py       shape runtime, old beside new, on variety.py's made-up histories
├── review_run.py        every prompt, sentence and judge question, in one file (text)
├── messages.py          read one person's messages, filtered (text)
└── unread.sh            unread messages, without marking them read (text)

tests/                   one file per module or stage; tests/fixtures/ holds the test-only helpers
docs/                    roadmap.md (the original plan), next-steps.md (what comes next),
                         milestone.md (status and measurements),
                         testers.md (for someone trying it on their own messages),
                         design.md (each file's choices and thresholds),
                         scaling.md (finding 27's benchmark), setup.md, results.md,
                         privacy.md, engineering.md, testing.md (moved
                         out of the README), these docs
```

Scripts marked "(text)", the page `conscience visual` writes, and the CLI's `--person`, `--label`, `--labelled`, `--examples`, `spot-check`, `places`, `people` and `suggestions`, print message text, names or places: run them in your own terminal. Everything else prints counts.
