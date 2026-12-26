# Milestones

Component breakdown and completion milestones for the local memory graph.
Started from the original plan in [roadmap.md](roadmap.md), which this file sequences into shippable units. Where the two differ, this file records what was built.

**Invariants that hold at every milestone:**
1. No network calls in the pipeline. Ever.
2. `chat.db` is never queried live — only a snapshot copy.
3. Every asserted fact carries message IDs back to its evidence.

---

## Module layout

The full layout, file by file, is in [structure.md](structure.md); how the stages fit together is in [architecture.md](architecture.md).

Each milestone writes into `memory.db` and reads only from the milestone before it. That boundary is what lets you rebuild any single stage without re-running the whole pipeline.

---

## Milestone map

| ID | Component | Outcome | Depends on | Demoable alone? |
|----|-----------|---------|-----------|-----------------|
| M0 ✅ | Foundation | Snapshot + offline harness | — | No |
| M1 ✅ | Ingestion | Clean `messages` table | M0 | Yes (counts) |
| M2 ✅ | Entity resolution | `person` table, handles merged | M1 | Yes |
| M3 ✅ | Graph schema | Nodes + evidence-bearing edges | M2 | Yes |
| M4 ✅ | Frequency shape | Per-relationship time series + changepoints | M2 | **Yes — first real "wow"** |
| M5 ✅ | Retrieval | Local embeddings + top-k selection | M2 | No |
| M6 ✅ | Narration | Cited sentences from local LLM | M5 | Yes |
| M7 | Verification | Groundedness rate — **the deliverable** | M6 | **Yes — the headline number** |
| M8 ✅ | Visualization | Force graph + timeline scrubber | M3, M4, M7 | Yes |
| M9 | Proof & packaging | Offline recording, README, repro | M7 | — |

M0–M4 done as of 2026-09-24; M5 done 2026-11-06. **Every owner-run check through M5 is closed (2026-11-06)**, on data refreshed that day with the 2026-11-05 audit fixes in: M1's timestamps against the Messages app, M2's top 20 each one human, M4's top-20 shapes still matching after six more weeks, and M5.4's picks for 3 relationships. M6 is built; its real run (M6.4) waits on the local model.

```mermaid
graph LR
  M0[M0 Foundation] --> M1[M1 Ingestion] --> M2[M2 Entity resolution]
  M2 --> M3[M3 Graph]
  M2 --> M4[M4 Frequency shape]
  M2 --> M5[M5 Retrieval] --> M6[M6 Narration] --> M7[M7 Verification]
  M3 --> M8[M8 Visualization]
  M4 --> M8
  M7 --> M8
  M7 --> M9[M9 Proof & packaging]
```

**Critical path to a credible project: M0 → M1 → M2 → M5 → M6 → M7.**
M3, M4, M8 make it *land*; M7 makes it *true*. If time runs short, cut M8 before M7.

---

## M0 — Foundation ✅

> **Status (2026-09-19): done.** Real snapshot taken (22,089 rows, 2 Contacts DBs), matches the live DB row-for-row including WAL-only rows; `doctor` passes every required check. Snapshot freshness is advisory, not a failure — Messages writes to `chat.db` constantly, so a working setup reads as "stale" most of the time.

**Goal:** a repo that can touch the data safely and prove it never phones home.

**Build**
- `scripts/snapshot.sh` — copies `chat.db` (+ `-wal`) and every AddressBook source, folds each into one self-contained file via SQLite's backup API, writes them to `<data dir>/snapshots/`, then `chmod a-w` them. Refuses cloud-synced destinations.
- `conscience/db.py` — opens snapshots read-only (`file:...?mode=ro`), opens `memory.db` read-write.
- `conscience/doctor.py` + `conscience/__main__.py` — `python -m conscience doctor` checks prerequisites, permissions, snapshot state, and that the snapshot's schema is what M1 expects; the entry point installs the network guard for every run, not just tests.
- Pinned deps, no cloud SDKs in the lockfile.
- `conscience/netguard.py` — blocks non-loopback connections, datagrams, and DNS (loopback stays open for Ollama in M6); `tests/conftest.py` installs it for every test.
- `tests/test_no_network.py` — proves the guard blocks TCP/UDP/DNS/HTTP and leaves Unix sockets working.
- `tests/test_dependencies.py` — fails if a cloud/telemetry SDK appears in `uv.lock`.

**Done when**
- [x] Snapshot script is idempotent and records source mtime + row count in a manifest.
- [x] Any accidental write to a snapshot raises, not corrupts.
- [x] The network-blocking test exists and passes (it's cheap now, and it's the test that keeps M5/M6 honest once you start pulling models).
- [x] The guard is installed by the pipeline entry point, not only by tests.
- [x] **Snapshot taken from real data** — `doctor` passes all checks.

**Gotchas**
- Reading `~/Library/Messages` requires Full Disk Access for your terminal/IDE. Grant it once, note it in the README. The Contacts databases are covered by the same grant — the separate Contacts permission governs the Contacts API, not raw file reads.
- A TCC grant does not reach already-running processes: the granted app must be quit and reopened.
- A path can be discoverable while unreadable, so any access check must open the file, not stat it.
- Re-snapshotting without re-ingesting is silent: the tables exist, the queries work, the answers are stale. `doctor` compares `ingest_runs.snapshot_sha256` with the manifest and fails when they differ.
- A preflight gate that passes a database the reader then chokes on is worse than no gate. `sources/imessage.py` declares `REQUIRED_SCHEMA` next to the queries that use it, `doctor` asks the source, and a test drops each declared column to prove both that the gate rejects it and that ingestion truly needs it.
- **iCloud Desktop & Documents sync uploads anything under `~/Documents`** — including a repo-local `data/` folder. Personal data therefore lives in `~/Library/Application Support/conscience`, and both the snapshot script and `memory.db` refuse any folder carrying the File Provider sync marker (`com.apple.file-provider-domain-id`).
- Copy the `-wal` file too, or you'll silently lose the most recent messages.
- The db and `-wal` are copied separately, so Messages can write between the two copies. The script retries until both are unchanged across the copy, and refuses to snapshot otherwise.

---

## Real-data profile (snapshot of 2026-09-18)

Measured before M1, as aggregates only. These correct the original plan:

| Finding | Number | Consequence |
|---|---|---|
| History starts **2023-10-23**, at full volume | 554 msgs in the first 9 days | This Mac's history begins when it started syncing, not when the relationships began. Data is **left-censored**: M2's `first_contact_date` means "first seen since 2023-10-23"; M4 must not read that start as relationships beginning. ~3 years is thin for detecting `seasonal`. |
| `attributedBody` is **typedstream** (`\x04\x0bstreamtyped…`), not NSKeyedArchiver | 21,999 of 22,089 rows carry one | Use `pytypedstream`; an NSKeyedArchiver/plist decoder won't parse these. |
| Messages needing the `attributedBody` parser | **336 (1.8%)** of real messages | Much smaller than feared. The `text` column already covers 97.7%. |
| Tapbacks/reactions | 3,658 (16.6% of rows) | Must be excluded, or every count in M4 is inflated by a sixth. |
| System items (`item_type != 0`: joins, renames) | 60 | Exclude alongside tapbacks. |
| Date encoding | 100% nanoseconds | The seconds branch is untested on this data; keep it for older exports. |
| Edited / unsent messages | 0 / 0 | Edge-case handling stays but can't be validated here. |
| Services | iMessage 17,718 · SMS 3,531 · RCS 840 | Three services mean differently formatted handles for one person — M2 normalization matters. |
| Group-chat share of 2023 received messages | **95%**; one sender alone is 30% | Group traffic dominates volume. M4 must separate **direct** from **group** frequency, or a chatty group member reads as a close friend. |
| Chats / handles | 185 direct, 17 group / 293 handles | Small enough to hand-verify M2's top 20. |

---

## M1 — Ingestion

> **Status (2026-09-19):** built and run on real data — 18,371 messages, **99.78% text coverage**, 281 repository tests passing. Refactored behind a source interface (schema v4): only `sources/imessage.py` knows about Apple; the measured real-data numbers are unchanged. Follow-up hardening covers multi-chat attribution, marker-decoder strictness, retry-consistent manifest timestamps, source-specific regions, full M2 invalidation, spot-check sampling, and CLI errors. The timestamp spot-check, the last box, was owner-confirmed 2026-11-06.

**Goal:** every message in `chat.db` becomes a row with real text and a real timestamp.

**Build**
- `sources/base.py` — the contract every source implements: `ChatRecord`, `MessageRecord`, `SourceData`, `Source`. Handles must be globally meaningful (E.164 phone, email, or `<scheme>:<id>`) so M2 can merge people across sources.
- `sources/imessage.py` — everything Apple-specific: the chat.db queries, the dual epoch, chat inference, tapback/system filtering. Emits canonical records, writes nothing.
- `sources/attributed_body.py` — typedstream (NSArchiver) decoder for the binary blob, via `pytypedstream`, with a byte-marker fallback for blobs it chokes on.
- `ingest/pipeline.py` — source-neutral writer: builds `chats`, `chat_members`, `messages`, `ingest_misses`, `ingest_runs`. Identity is `(source, source_id)`, so a second source never renumbers anything. `PRAGMA user_version` guards the layout: memory.db is fully derived, so an old one is dropped and rebuilt. Full rebuild in one transaction per run.
- `python -m conscience ingest` (prints counts only) and `python -m conscience spot-check` (prints text — run it yourself).

**Done when**
- [x] **≥98% of non-attachment, non-tapback rows have non-empty text.** 99.78% of 17,186. Misses tracked in `ingest_misses`: 37 `no_text` (26 empty rows with nothing to decode, 4 Digital Touch sketches, 7 others), 142 `unknown_recipient`.
- [x] Timestamps spot-check correctly against the Messages app for 10 random messages across different years. **Owner-confirmed 2026-11-06** (`conscience spot-check`).
- [x] Group chats resolve to all participants, not just the last sender — including 5 people who posted and later left (`chat_members.is_current = 0`).
- [x] Every message row is tagged `direct` or `group`, so M4 can separate the two. 6,439 direct / 11,932 group.
- [x] `text_source` records whether text came from `text` or `attributedBody`: 17,103 column, 245 blob.
- [x] Decoder validated against ground truth: on the 21,659 rows carrying both `text` and a blob, both decoders reproduce `text` exactly (100%).
- [x] The pipeline is source-neutral: a second source ingests alongside iMessage with colliding source ids, its own chats, members and misses (`tests/test_sources.py`).

**Gotchas**
- **Two epochs, not one.** Newer rows are nanoseconds since 2001-01-01; older rows are *seconds* since 2001-01-01. Branch on magnitude (`date > 1e11`) or every pre-2013 message lands in 1970.
- Tapbacks (`associated_message_type != 0`) are not messages — exclude them or they inflate every count in M4. Same for system items (`item_type != 0`).
- Edited messages keep the original in `text` and the edit in `message_summary_info`. Decide once, document it. *(None in this data; the original text is ingested.)*
- **Messages can lose their chat.** 1,263 rows (5.7%) had no `chat_message_join` row and appear in no deletion table — dropping them would carve a fake gap into Nov 2024–Apr 2026. `cache_roomnames` is set on every group message and on no direct one (validated on 17,152 linked rows), so an orphan without it was direct. Result: 785 re-linked to the sender's only direct chat (`chat_source = 'inferred'`), 292 kept with a known `counterpart` but no chat, 142 sent by you with no recorded recipient (logged, excluded from per-person counts).
- **`chat_handle_join` lists current members only.** People who left a group vanish from it while their messages stay; M1 adds them back as former members.
- The decoder can be validated without reading anything: most rows carry both `text` and a blob, so compare decoded blobs to `text` and print only the agreement count.
- This is the milestone that eats the most time. It is also the one that makes the project not look like a tutorial. Budget accordingly.

---

## M2 — Entity resolution

**Goal:** one human = one node, regardless of how many handles they have.

### What the data says (measured 2026-09-19, aggregates only)

| | |
|---|---|
| Handles in use | **250** — 188 US E.164 phones, 33 short codes, 20 emails, 5 international (+63/+44/+35x), 3 non-person (2 alphabetic SMS senders, 1 `urn:biz:` Business Chat), 1 phone without `+` |
| Contacts available | **49 records, 44 phone numbers, 1 email address**, across 2 AddressBook DBs with no overlapping record UIDs (the local one holds 2 records, 0 numbers) |
| Phone formats in Contacts | 5 distinct: `+99999999999`, `(999) 999-9999`, `+9 (999) 999-9999`, `9999999999`, `9 (999) 999-9999` |
| Apple's own merge hint | **Unavailable** — `handle.person_centric_id` is empty for all 293 handles |
| Region for local-form numbers | `handle.country` is **CA** for every handle (not US). `+1` is shared, so E.164 output is identical either way |
| Handles after normalization (M2.1) | 263 handles → 263 distinct keys: 206 phone (190 `+1`, 14 `+63`, 2 other), 20 email, 33 short_code, 3 business, 1 unknown |

Two consequences the original plan didn't account for:
1. **Contacts can name at most ~44 of 188 phone handles.** Most people will stay anonymous, named by number. That is acceptable, but the graph must be designed for it rather than assuming names exist.
2. **The 20 email handles cannot be merged by any automatic signal in the data.** They are Apple IDs; Contacts holds exactly one email, and `person_centric_id` is empty. Merging them needs evidence-ranked *suggestions* a human confirms — never an automatic merge, which would silently fuse two people and corrupt every downstream number.

### Tasks

| # | Task | Deliverable | Done when |
|---|---|---|---|
| **M2.1** ✅ | Normalize + classify handles | `resolve/handles.py`; every raw handle → `(key, kind)`, kind ∈ phone, email, username, short_code, business, unknown. Keys are scheme-prefixed (`tel:`, `mailto:`, `user:`, `shortcode:`, `biz:`, `raw:`) so kinds can never collide | **Done 2026-09-19.** 263/263 classified: 206 phone, 20 email, 33 short_code, 3 business, 1 unknown. Region comes from each source's own country hints (`handle.country` is **CA** here), with deterministic per-source fallback; all 5 Contacts formats covered by tests |
| **M2.2** ✅ | Read Contacts | `resolve/contacts.py` → `contacts`, `contact_handles` | **Done.** 47 contacts (46 + 1), all named, 45 with a handle; 44 phone + 1 email, all normalized. Only `ABCDContact` rows count — the raw table also holds a group, a container and a metadata row. Numbers go through M2.1, so `(613) 555-0123` in Contacts meets `+16135550123` in messages |
| **M2.3** ✅ | Build people | `persons`, `person_handles`, a `person_messages` view (counterpart in a direct chat, sender in a group) and `person_reciprocity` (direct traffic each way, group traffic apart, and what the source lost) | **Done.** 229 people (45 named, 184 anonymous); every key belongs to exactly one person; **100% of attributable messages** (18,020) resolve to someone |
| **M2.4** ✅ | Identify *me* | sources report `self_handles`; M1 stores `handles.is_self` | **Done.** 3 own handles (2 numbers + an Apple ID) collapse into one self person, excluded from the people you talk to. Apple's `tel:`/`E:` prefixes are stripped by the source |
| **M2.5** ✅ | Separate non-people | `persons.kind` ∈ person / organization / unknown | **Done.** 36 organizations (33 short codes + 3 business senders) and 1 unclassified handle excluded from relationships; 17,776 messages attributed to real people |
| **M2.6** ✅ | Merge suggestions (the hard part) | `resolve/suggest.py` → `merge_suggestions`, shown by `conscience suggestions` | **Done.** Last owner-data measurement: 19 unnamed email handles; 3 had candidates (7 suggestions, best score 5), 16 had none. A shared social circle is required to open a case; same-group handoff evidence is capped and limited to 180 days; overlapping posting windows disqualify; timing alone is never enough. Every stored suggestion carries supporting boundary message IDs for review |
| **M2.7** ✅ | Overrides | `overrides.toml` beside the data (**TOML, not YAML**: `tomllib` is stdlib, so no dependency and nothing executable). merge / separate / name / kind | **Done.** Applied after automatic resolution; re-running `resolve` rebuilds identities without re-ingesting; keys that match nothing are reported as likely typos, and a misplaced field inside `[[merge]]` is refused rather than silently swallowed (a real TOML trap) |
| **M2.8** ✅ | Verify | `resolve/verify.py` → `conscience verify` (counts only): 6 invariants + 7 reviews, plus owner-run `conscience people -n 20` | **Built and passing.** Invariants hold on real data; 3 judgement calls left for you. Identity itself is still yours to confirm |

Dependency: `phonenumbers` (pure-Python libphonenumber port, fully offline) for M2.1. Note that libphonenumber rejects `555` numbers, so test fixtures need real-format numbers.

**M2 notes (built):**
- Steps build on each other (handle_keys → contacts → persons → suggestions), so re-running an early one invalidates the rest. That order lives once in `resolve/__init__.py`; without it, rebuilding `contacts` fails on the foreign key `persons` holds.
- Contacts cover 45 of 229 people. The remaining 184 stay anonymous, named by handle — a fact about the data, not a matching failure.
- Verification splits cleanly: what a machine can settle (mapping, attribution, one self) fails the run; what it cannot (an anonymous person worth naming, a "service" you reply to, two cards for one human) is surfaced as a review pointing at `overrides.toml`. Identity itself no query can settle.
- **Direction is only meaningful in a direct chat.** `person_messages` holds no group messages you sent, because such a message was addressed to nobody in particular — so `sum(is_from_me)` over that view reads "never replied" for anyone you only see in groups. On real data that view holds 11,723 group messages received against 0 sent. `person_reciprocity` is the surface for the question: direct counts each way, `group_broadcast` (your group messages attributed to every member, so never comparable with the direct counts), and `sent_unattributed`.
- **142 messages you sent have no recipient in the source at all** — direct chats Apple never linked to a chat row. They cannot be recovered: timing gives only 25 unambiguous candidates at ±2 minutes, and fewer as the window widens. Instead, `person_reciprocity.sent_complete` is 0 wherever nothing was recorded back *and* lost messages sit within a day of the conversation. 4 people are in that state. Nothing downstream may call those relationships one-way.
- A *missing* self person is advisory — a source may simply not report the handles you send from. *Two* self people is a failure: the collapse broke.
- Merge evidence is genuinely thin: `person_centric_id` is empty, Contacts holds one email, and **0 of 21** email local-parts share a word with any contact name (11 look machine-generated). One email handle carries 3,372 messages and is neither you nor a contact.

**M2.1 notes (built):**
- `handles(id, source, raw, region, transport)` is written by M1's pipeline (schema v3) because only the source knows a handle's region; `handle_keys(handle_id, key, kind, value)` is M2's derivation, dropped whenever a re-ingest rebuilds `handles`.
- One 8-digit numeric handle stays `unknown`: it behaves exactly like a service sender (4 messages, all received, 7 minutes apart, 135-char average), but 8 digits is neither a short code nor a dialable number. Classifying it by guess would silently drop a person from the graph, so it is flagged for `overrides.toml` (M2.7) instead.
- Nothing merged automatically: all 263 raw handles produced distinct keys, confirming Apple had already canonicalized them.

**Done when**
- [x] Hand-verify your **top 20 contacts by volume**: each has exactly one `person_id`, and no two people are merged. **Structure verified 2026-09-20:** all 20 hold exactly one handle, so none is a merge; no person carries handles from two Contacts cards, and no card is split across two people. 13 are named, 7 anonymous. **Identity owner-confirmed 2026-11-06** (`conscience people`): each is the human expected.
- [x] A report prints: handles matched, handles anonymous, people with ≥2 handles. 45 named / 184 anonymous / 0 with more than one handle. The third number is the one that catches a wrong merge: a bad merge shows up as one person where there were two, and nothing else in the report moves.
- [x] Re-running with a changed `overrides.toml` rebuilds identities without re-ingesting. Proven by test: M1's six tables are compared against their state before the first resolve, and a merge, a separate and a plain re-run all leave them untouched.
- [x] No email handle is merged onto a phone handle without recorded evidence and confirmation. Exactly one person mixes the two: **you**, from the handles the source itself flags as yours. 7 suggestions are stored and none is applied.
- [x] `conscience verify` gates the milestone: invariants fail the run, judgement calls surface as reviews.

**Verification on real data (2026-09-19).** All invariants hold: every handle maps to a person, every person has a handle, 18,020/18,020 messages attributed, exactly one self, every contact handle mapped. Three reviews are open for you: 7 anonymous people with 100+ messages, 1 unclassified handle (4 messages), and **1 name held by two people** — two Contacts cards for one human, mergeable in `overrides.toml`. Coverage: **64% of attributed messages are with named people; your top 20 correspondents account for 92% of all traffic.**

**Gotchas**
- Multiple AddressBook `Sources/<UUID>/` directories exist (iCloud + local). Read all of them and dedupe by record UID.
- Phone formats vary within one contact card: `+1 (555) 123-4567`, `5551234567`, `+15551234567`. Normalization *is* the milestone.
- Unglamorous, but every downstream number — frequency, ranking, graph weight — is wrong if this is wrong. Verify by hand before moving on.
- `handle.person_centric_id` looks like the answer to handle merging, but it is empty on this machine. Check before relying on it.
- A wrong merge is worse than a missed one: two people fused into one node corrupts every later statistic and is invisible in aggregate reports.

---

## M3 — Graph schema

**Goal:** an inspectable graph where every edge points at the messages that justify it.

**Build**
- `graph/schema.py` — `nodes` (person / place / event), `edges(source_id, target_id, type, weight, evidence)` with evidence as a JSON array of message IDs, and `graph_gaps` for what the source is known to have lost.
- `graph/ner.py` — spaCy `en_core_web_sm` over message text for `GPE`/`LOC`/`FAC`.
- `graph/build.py` — co-presence edges from shared chats, conversation edges from direct messages, mention edges from NER hits.

### Tasks

| # | Task | Deliverable | Done when |
|---|---|---|---|
| **M3.1** ✅ | Schema + the edges that need no NLP | `graph/schema.py`, `graph/build.py`, `conscience graph`: `messaged` (direct, directed, evidence-bearing) and `co_present` (shared group chat, undirected) | **Done.** 230 person nodes, 351 edges (157 messaged over 6,053 direct messages, 194 co-present pairs), 14 recorded gaps. Empty evidence, self-edges and a double-stored undirected edge are all refused by CHECK constraints. The 81 people with no edge are 80 who never wrote or received anything here plus one who posted once in a group nobody else posted in |
| **M3.2** ✅ | Place extraction | `graph/ner.py` — spaCy `en_core_web_sm`, `GPE`/`LOC`/`FAC`, then seven filters; `place_candidates` keeps the rejects with their reason; `conscience places` shows them | **Done.** 17,348 messages in 20s → 175 raw candidates → **7 kept**. The first pass kept 16 and the owner spot-check found a first name, a surname read as a country, chat slang and the pronoun "us" among them; three rules closed those holes and the list read clean on re-check (2026-09-20) |
| **M3.3** ✅ | Mention edges + the `event` question | `mentions` edges (person → place) with evidence; `place_mentions` holds every mention, not a sample | **Done.** 7 place nodes, **32 mention edges over 57 messages**. Every place node is reachable by construction — a place only an organization ever named gets no node, because M2.5 keeps organizations out of the graph. **Events deferred, with the measurement that ruled them out** (below) |
| **M3.4** ✅ | Verify + CLI | `graph/verify.py` — 6 invariants + 2 reviews, run by both `conscience graph` and `conscience verify` (counts only) | **Done.** All six hold on real data, both reviews quiet. A missing graph is advisory, not a failure — it is a step not yet run. A test asserts the report prints no message text |

**Done when**
- [x] Every edge row has a non-empty `evidence`. Enforced with a CHECK constraint rather than a convention, and a second invariant checks the cited messages actually exist.
- [x] Places appearing fewer than N times are filtered. N is 3, alongside six other rules; every rejection is kept with its reason, and the sensitivity table is below.
- [x] Spot-check the extracted places: **owner-read 2026-09-20**. The first pass kept 16 and the check found a first name, a surname read as a country, chat slang and a pronoun; three rules closed those holes and the remaining 7 read clean.
- [x] `conscience graph` and `conscience verify` gate the milestone: 6 invariants fail the run, 2 judgement calls surface as reviews.

**M3.4 notes (built):**
- The invariants are the ones whose failure would be inherited in silence: a citation pointing at no message, a node whose person was rebuilt, an edge weight that disagrees with M2, a place nobody named, a co-presence pair stored twice, and a lost side with no gap recorded.
- **A graph that exists is current.** Re-running any earlier step drops it, so there is no such thing as a graph built from people who have since been rebuilt. That is enforced by the teardown order rather than checked here, which is the stronger place for it — and a test now asserts that every table the graph layer creates appears in that list, because it went stale three times in two days, once per new table.
- A source that never reports the owner's own handles has no direction to check: `messaged` edges need an owner to point at or away from. M2.4 treats a missing self as a fact about the source rather than a fault, so the weight invariant abstains instead of reporting every relationship as wrong. iMessage reports self handles, so this only bites the second source — which is when it would have been hardest to diagnose.
- `conscience verify` runs M2's checks and M3's together; `conscience graph` runs M3's immediately after building, so a broken build fails on the spot rather than at the next milestone.

**Constraints inherited from M2** (read before writing `build.py`)
- Edge weight must come from `person_reciprocity`, not from counting `person_messages`. Mixing `group_broadcast` into a direct count multiplies one message by the size of the chat.
- Co-presence in a group is a different edge type from a two-way conversation. Do not let the first stand in for the second.
- Where `sent_complete = 0`, the edge may carry volume but must not carry direction.
- Row order is not chronological: `ROWID` order in the source is insertion order. Always `ORDER BY ts_unix`.

**M3.1 notes (built):**
- Only `persons.kind = 'person'` becomes a node. Organizations carry 244 direct messages here, and every one of them would otherwise look like a relationship.
- Co-presence requires that both people *posted*, not that both were members. Membership has no message behind it, and an edge with no evidence is the one thing this schema refuses.
- Weight is a per-type unit and the units do not add up: one group message is behind every pair in the room, so summing co-presence weights counts it many times over. Only `messaged` weights are message counts.
- Evidence is a bounded, evenly spread sample (20 IDs) plus the true total. The busiest edge here stands on 822 direct messages, and the busiest co-presence pair on 4,947.

**M3.2 notes (built):**
- The model is a pinned dependency (`en_core_web_sm` as a wheel URL), not a `spacy download`. A fresh clone gets it from the lockfile, and the pipeline never reaches for it at runtime — verified loading under the network guard.
- **The filtering is the work, not the extraction.** 175 raw candidates, 168 dropped:

  | dropped for | n | what it catches |
  |---|---|---|
  | `no_place_context` | 64 | never once written as somewhere you go ("in X", "at X") |
  | `never_capitalized` | 52 | the signal the model itself leans on hardest |
  | `common_word` | 22 | a stop word, or a word written far more often than it is a place |
  | `too_rare` | 15 | fewer than 3 mentions |
  | `too_short` | 10 | under 3 characters and not a known abbreviation |
  | `a_contact_name` | 4 | a word from a name in your own address book |
  | `ambiguous` | 1 | more non-place labels than place labels |

- **The first pass kept 16, and reading them was the only way to find out it was wrong.** The spot-check turned up a first name, a surname the model read as a country, a piece of chat slang and the pronoun "us". Each had slipped a different hole, and each is now closed by its own rule:
  - a name in Contacts → `a_contact_name`. The model has no idea who you know; your address book does.
  - "us", written 112 times and called a country 6 of them → `common_word`. The corpus catches what a stop list misses.
  - a first name never used as a destination → `no_place_context`. This is the rule that separates a name the model misread from an actual country, and it is the single most effective one: 64 candidates.
  - chat slang under three characters → `too_short`, which had already caught it.
- The cost is recall: 16 → 7. Two more would pass at 2 mentions instead of 3. `conscience places --rejected` shows every casualty with its reason, so loosening is a one-constant change rather than a rewrite.
**M3.3 notes (built):**
- **A mention belongs to whoever wrote it.** `person_messages` answers a different question — for a message you sent it names the *recipient* — so building mentions from it would credit every place you named to the person who read it. Authorship comes from `messages.sender`, with `is_from_me` meaning you.
- `place_mentions` stores every message naming a place, not a sample. The sample is fine as evidence on an edge; it cannot be used to work out who said what.
- A place node exists only where some person in the graph can be shown to have named it. 7 of the 64 kept mentions come from organizations, which M2.5 keeps out of the graph, so they produce no node. That makes the milestone's reachability bar structural rather than a thing to check.
- **`event` nodes are deferred, and here is the measurement.** The corpus has 775 `DATE` entities across 333 distinct strings:

  | | n | share |
  |---|---|---|
  | relative words only ("tomorrow", "the weekend") | 468 | 60% |
  | names a month or a year | 183 | 24% |
  | has a number but no month or year | 124 | 16% |

  Three fifths carry no calendar anchor, and the anchored ones still name a *time*, not a happening. An event node built from these would assert that something occurred while citing only a date — the exact shape of claim this project refuses. `nodes.kind` still permits `event`, so the decision is reversible without a migration; the work belongs with narration in M6, where a claim carries its citations.

- **The graph must not outlive what it was built from.** M3.1 shipped without a teardown order and broke both steps below it: `nodes.person_id` is a foreign key into `persons`, so `conscience resolve` and `conscience ingest` each failed outright with `FOREIGN KEY constraint failed` on any database that had a graph. M1 and M2 now drop the graph first, importing the list from `conscience.graph` rather than keeping a second copy of the names.
- Extracted places go with it. They quote message ids — which `ingest` hands out afresh — and they are filtered against your contact names, which `resolve` rebuilds. Keeping them would mean evidence pointing at whichever message inherited the number.
- `ORG` is deliberately not a place label: it catches every brand and app people mention. The price is real — "Union Station" comes back `ORG`, not `FAC` — and it is still the cheaper mistake.

**Gotchas**
- spaCy is trained on news, not lowercase texting. Precision will disappoint. Filter aggressively; you need *enough* structure to hang narrative on, not a perfect knowledge graph.
- Store evidence IDs at write time. Reconstructing them later is miserable.
- A busy relationship has thousands of messages behind it. Evidence is therefore a bounded, deterministic *sample* plus a total count — not the whole list — or `memory.db` fills with duplicated IDs.

---

## M4 — Frequency shape

**Goal:** detect how a relationship's pace changed — with no LLM at all.

**Build**
- `signal/frequency.py` — per-person weekly message counts, **zero-filled across the full span** (missing weeks are the signal).
- `signal/changepoints.py` — `ruptures` (Pelt + rbf) over the series; classify into `steady`, `faded`, `reawakened`, `seasonal`, `new`.
- CLI: `conscience shape` → sparkline + detected shifts with dates.

### Tasks

| # | Task | Deliverable | Done when |
|---|---|---|---|
| **M4.1** ✅ | Weekly series | `signal/frequency.py` — `relationships` (with the eligibility gate and its reasons) and `relationship_weeks`, zero-filled across the corpus | **Done.** 153-week corpus, 161 relationships, **25 with a shape to read** (9 direct, 16 group) across 21 people; 3,825 zero-filled weekly rows, **81% of them empty** |
| **M4.2** ✅ | Changepoints + shapes | `signal/changepoints.py` (detector), `signal/shapes.py` (storage), `conscience shape` (counts only) | **Done.** On your data: 25 relationships → **17 faded, 6 new, 2 steady, 0 reawakened, 0 seasonal**; 35 changepoints, each dated with the messages either side. Tuned against synthetic series matched to the real data's statistics rather than the real relationships, which would mean reading them: **86% balanced accuracy on 500 held-out series**, seasonal never falsely claimed |
| **M4.3** ✅ | CLI + verify | `signal/verify.py` — 6 invariants + 2 reviews, run by `shape` and `verify`; `signal/display.py` — `shape --list` and `shape --person NAME` (owner-run) | **Done.** All six hold on real data. **20 of your top 20 shapes match your memory** (bar: 15). The list numbers each relationship with a sparkline of the signal the detector reads; the detail gives the months they were active, which chat, and every change dated with the message either side |

**Done when**
- [x] For your top 20 contacts, the assigned shape **matches your own memory for ≥15 of them.** This is the honest test. **Owner-confirmed 2026-09-24: 20 of 20** — no line of the first 20 wrong. Judged on the list after the three fixes the owner's own output prompted (pauses no longer read as reawakening, "quiet" instead of a false "silent", dates instead of week numbers); two earlier readings of the list found those, not a wrong shape.
- [x] Every detected changepoint reports a date and the messages bracketing it. 51 on real data; `first_after` is NULL only for the 6 that stopped with nothing said since, and the schema refuses a changepoint with neither side.
- [x] People below a volume floor are excluded, not classified from noise. Two gates, not one: **50+ messages and 12+ active weeks.** The second matters — 13 people clear the message floor, only 9 clear both, and the 4 it removes are bursts rather than relationships with a pace.

**M4.1 notes (built):**
- **The zeros are the point.** 81% of the weekly rows for eligible relationships are empty, and a relationship that ran hot and stopped is indistinguishable from one still going if you only count the weeks with messages in them. Every series spans the whole corpus, from the first message to the last, so two people are always compared over the same weeks.
- Weeks start Monday 00:00 UTC rather than at the first message, so a boundary means the same thing for everyone and a printed date is one you can look up.
- Direct and group are separate series and are never summed, carrying M3's rule forward: a group message is addressed to the room, and adding the two would let a busy group chat make an acquaintance look close.
- `direction_known` is NULL for a group and 0 for a direct relationship whose sent side M2 lost. The two are different facts — not applicable, versus applied and lost — and one relationship here is in the second state.
- Eligibility is a gate, not a filter: all 161 relationships get a row saying whether they qualify and why not, the same way `place_candidates` keeps its rejects. 130 are excluded for volume, 6 for being bursts.

**M4.2 notes (built):**
- **The penalty could not be tuned on the real data** — that would mean reading who each relationship is with. It was tuned instead on synthetic series whose statistics match the real ones, measured as counts only (`tests/fixtures/series.py`). The one number that decided everything: an active week's count has **variance ~20x its mean** (p90: 114x). A detector tuned on well-behaved data finds a changepoint at every burst.
- **Signal and cost were chosen by measurement, not taken from the plan.** Sweeping three signals x two costs x ten penalties over 300 series with planted changepoints:

  | signal | cost | best balanced accuracy |
  |---|---|---|
  | **week active at all** | **l2** | **67%** |
  | week active at all | rbf | 61% |
  | log(1 + count) | l2 | 61% |
  | Anscombe (variance-stabilised count) | l2 | 54% |

  Whether a week had any message beats how many it had: a friendship is not closer in a week someone sent forty photos. `rbf`, the milestone's suggestion, loses by 6 points.
- **The confusion matrix found three different failures**, and only two were fixable:
  - *new read as reawakened* — a stray message inside the silence before a relationship began made a spurious on-off-on. A stricter "off" threshold (8%, from 5%) fixed most of it.
  - *seasonal read as faded*, 39 times in 60 — the sparsest yearly bursts fell below the segmentation. A second test that folds the series by year (**same 8 weeks, 3 years running, 70%+ of all activity**) raised seasonal recall 25% → 75% and "faded" precision 57% → 77%, without once calling anything seasonal that was not.
  - *reawakened read as steady* — partly **unfixable, and worth knowing**: for a relationship active in 20% of weeks, a 20-week silence happens by chance about a third of the time. Some quiet spells are indistinguishable from how often two people talk.
- **Held-out result**, on 500 series no sweep ever saw (after the gap rule below):

  | truth \\ called | steady | faded | new | reawakened | seasonal | recall |
  |---|---|---|---|---|---|---|
  | steady | 98 | 0 | 1 | 1 | 0 | 98% |
  | faded | 3 | 96 | 0 | 1 | 0 | 96% |
  | new | 2 | 2 | 87 | 9 | 0 | 87% |
  | reawakened | 18 | 1 | 2 | 79 | 0 | 79% |
  | seasonal | 8 | 22 | 0 | 2 | 68 | 68% |
  | **precision** | 76% | 79% | 97% | 86% | **100%** | |

  86% balanced. The synthetic data's burstiness tail is milder than the real one (p90 dispersion 55 vs 114), so treat it as an upper bound. **The real test is still yours**: ≥15 of your top 20 matching your own memory.
- **The owner's real list found three things the calibration could not** (2026-09-24):
  - *"Reawakened" fired on ordinary pauses.* A parent texted nearly every week was "reawakened" after an 8-week break; another relationship after 6. Faded and new needed 12 weeks of silence, but a gap in the middle needed only 4 — and every gap the calibration planted was 20+ weeks, so nothing tested a short one. A quiet spell now needs 12 weeks wherever it falls, and shorter ones fold into the activity around them. Reawakened went 2 → 0 on the real data, changepoints 51 → 35 — and on held-out data balanced accuracy rose **82% → 86%**, "new" recall 70% → 87%: the flaw had been costing accuracy everywhere, not just here.
  - *"Silent for the last N weeks" was false for 11 of 17 fades.* The quiet stretch is correctly a regime of silence, but it had a message or two in it. Descriptions now say "quiet since <date>, N weeks — messages in only K of them, the last in <date>", and keep "silent" for the 6 that were.
  - *"Began in week 59" was false for 5 of 6 new relationships*, which had earlier messages; now "took off in <date>, after messages in K earlier weeks". And every description gives a month and year instead of a week index.
- **"17 of 25 faded" was checked against a plain fact.** 16 relationships have had no messages at all for 12+ weeks, and the detector calls every one of them faded. The 17th had a single brief exchange (2 messages, one week) in three months of otherwise dormant relationship — faded by the rule that one exchange is not a regime. Group chats account for 13 of the 17, which fits: group chats tend to be about something, and end with it.
- **The current week is left out.** The snapshot is taken part-way through it; counted as a full week it would make every relationship drop off at the moment it was measured.
- A changepoint is a switch between "on" and "off" only. A relationship that cooled from daily to weekly without ever going quiet reads as steady — a deliberate limit: level shifts inside "on" were noise at the burstiness measured here.
- `direction_known` is carried onto each shape. None of the five shapes depends on direction, but the one relationship whose sent side M2 lost must never be narrated as "you stopped replying".

**M4.3 notes (built):**
- The invariants each guard a way M4 could be wrong without anyone noticing: a relationship past the gate with no shape; a series missing its empty weeks (which hides precisely the silences M4 reads); weekly counts that disagree with M2; a bracket citing a message from the wrong relationship or the wrong side, or claiming silence where something was said; a shape contradicting its own on/off pattern; and a lost direction carried wrongly onto a shape.
- **One of them was wrong as first written, and a test caught it.** The zero-fill check took the expected number of weeks from the table it was checking — so if every series lost its empty weeks at once, the expectation shrank to match and it reported "all 30 weeks, empty ones included". The span now comes from the messages' own timestamps. A check that compares a table with itself cannot see a loss that happens everywhere.
- Mutation testing then found **two of the new tests passing for the wrong reason**: one nulled a bracket and filled the other with someone else's message, so it failed on the wrong clause; the other tested a 10%-active stretch, which rounds to a visible bar anyway, so it never exercised a sliver rounding down to blank. Both rewritten; all five mutations now fail a test.
- `DIRECTION_DEPENDENT` is empty — none of the five shapes says who went quiet — so that half of the direction invariant is vacuous today. It is there for the first shape that would need it; the other half (the flag copied faithfully from `relationships`) is not vacuous and is tested.
- The bare `conscience shape` prints counts only, with a test that runs it through the real CLI and asserts no name, handle or message text appears. Showing never rebuilds.
- **Audit before closing M4** found five things, all fixed:
  - Advice named the layer a missing table belongs to, not the first step not yet run — on an empty database, `places` said "run `graph`", which fails at once. It now walks back through each step's prerequisites and names the earliest missing.
  - A test passed locally only because it read the owner's real `memory.db`; CI, with no such file, failed it. Nothing was written, but a result depended on personal data. conftest now isolates the whole suite from the real data directory before anything can look it up, and a test asserts that.
  - `--person` matched names with SQLite's `lower()`, which folds only ASCII, so a name beginning with an accented capital could never be found. No name in this Contacts has one; the next might. Also read `_` as a wildcard. Now matched in Python.
  - `--list` with nothing eligible printed nothing and exited 1; `--person` on a contact who never wrote printed only the name. Both now say why.
- **The owner's `--person` example (2026-09-24) was correct and hard to read**, in three ways now fixed: a stop and the start after it bracket the same silence, so the same two messages were quoted twice — now one "quiet <date> → <date>, N weeks" entry; the pattern was shown as `off-on-off-on-off` — now "active Feb – Jun 2025, then Feb – Mar 2026"; and a group relationship joins every chat you share with someone, so each active stretch now names the chat it happened in, since two stretches a year apart can be two different groups. Checked across all 21 people with a shape: no message quoted twice, no pattern code left.
- Week labels are the calendar date the week starts on; message times are local. Weeks begin Monday 00:00 UTC, so in Eastern time a Sunday-evening message sits in the next week — the label says which Monday, and the bracketing messages show the real moment.

**Gotchas**
- Zero-fill before smoothing, or gaps vanish and "reawakened" becomes undetectable.
- Tune the `ruptures` penalty on real data; the default over-segments chatty threads.
- **This is your first demoable result and it needs no model.** Get it working before writing a line of LLM code — it de-risks the whole project.

---

## M5 — Retrieval

**Goal:** given a relationship, select the handful of messages worth narrating.

**Build**
- `retrieve/embed.py` — `all-MiniLM-L6-v2` over conversation *windows* (3–5 messages), not lone messages. Cache by content hash so re-runs are free.
- `retrieve/index.py` — flat NumPy matrix + cosine similarity. At tens of thousands of messages this beats adding a dependency.
- `retrieve/select.py` — compose a candidate set: earliest exchanges + peak-frequency period + M4 changepoint neighborhoods + M3 event mentions, then diversify (MMR) so you don't return five phrasings of the same night.

### Tasks

| # | Task | Deliverable | Done when |
|---|---|---|---|
| **M5.1** ✅ | The model | `retrieve/model.py` (pin), `retrieve/wordpiece.py`, `retrieve/embed.py`, `scripts/fetch_model.py`, an advisory `doctor` check | **Done.** Pinned by revision and sha256, fetched once, verified on every load. Reproduces sentence-transformers to 5.6e-6 on 12 reference sentences and token for token on 30 tokenizer edge cases. **~470 windows/s** on this Mac's CPU |
| **M5.2** ✅ | Windows + cache | `retrieve/windows.py`, the embedding cache, `conscience retrieve` (counts + runtime) | **Done.** 17,153 messages → 2,077 conversations → **4,550 windows**, 4,313 distinct texts. **Full pass: 6.1 s on CPU** (710 windows/s), logged in `embedding_runs`. **Re-run: 0 embedded, 0.5 s.** Every one of the 25 eligible relationships has windows |
| **M5.3** ✅ | Selection | `retrieve/index.py`, `retrieve/select.py`, `retrieve/verify.py`, run by `retrieve` and `verify` | **Done.** 25 of 25 relationships, 8 windows each. Every pick labelled with the moment it stands for — earliest 64, busiest 67, a change 74, most recent 51, a place 24 — and **all 284 labels verified** against the source. Picks average **0.16** similarity to each other, against 0.23 for the wordiest windows. 7 invariants hold on real data |
| **M5.4** ✅ | Owner check | `retrieve/display.py` — `conscience retrieve --person NAME` (owner-run: shows text) | **Done: owner-confirmed 2026-11-06** on refreshed data. For 3 relationships, are the windows ones you'd have picked yourself? Each is shown whole, oldest first, with the moment it stands for ("last before it went quiet, Mar 2025"). Runs cleanly for all 21 people with a selection, checked without reading any of it |

**M5.1 notes (built):**
- **ONNX Runtime, not PyTorch.** The same network and the same weights, run by a ~15 MB inference library; the plan's model needed a training framework several hundred MB larger to do less. The reference output comes from real sentence-transformers, run once in a throwaway environment on made-up sentences (`tests/fixtures/make_minilm_reference.py`); the fixture it wrote is what the test suite holds this code to.
- **The tokenizer is written here, ~100 lines.** Hugging Face's `tokenizers` depends on `huggingface-hub`, a client for their servers with its own native transfer library — now banned from the lockfile alongside the cloud SDKs. BERT's WordPiece is small and fixed, and it has to match the Rust implementation sentence-transformers actually runs, which differs from the Python original at the edges (a control character that is also whitespace is removed, not spaced). 16 of 17 deliberate breakages of it and the embedder fail a test; the 17th is equivalent to the original.
- **Fetched once, never by the pipeline.** `scripts/fetch_model.py` is the only code that downloads, like `uv sync` for spaCy's model or `ollama pull` for M6: two public files at a pinned revision, checked against pinned sha256s before they are installed read-only. The loader checks them again every time, because a cached vector is only reusable if the model that made it is byte-for-byte the pinned one. The model lives in `~/Library/Caches/conscience/models` — not personal data, so outside the data directory the tests are walled off from, and never cloud-synced.
- **The int8 model is not worth it here.** A quarter of the size, but no faster on this CPU (411 vs 473 windows/s) and further from the reference (cosine 0.985).

**M5.2 notes (built):**
- **A conversation ends after an hour of silence** — measured, not assumed. The gaps between consecutive messages are bimodal: median 18 seconds, 88% within the hour, and then almost nothing until days: stretching the cut to 12 hours reaches only 93% and changes the window count by under 10%.
- **A direct conversation is keyed by person, not by chat.** 434 direct messages have no chat at all, and six people exist only in that form; keying by chat would have split them off or lost them. A group conversation is the room, you included.
- **Windows hold up to five messages; the last two of a conversation are balanced** (7 → 4 + 3, never 5 + 2), so appending messages changes at most those two and every earlier window keeps its text — and its cached vector. 651 conversations are a single message whatever the cut: the lone texts the plan warns embed to noise. They are kept, and left for selection to weigh.
- **The cache is keyed by model and the hash of a window's text, never by an id.** It is the one derived store deliberately left out of every teardown — M1 renumbers every message, and a cache keyed by id would re-embed everything after each ingest. Batches commit as they go, so an interrupted run keeps what it finished; vectors no window needs any more, or made by a model no longer pinned, are removed, so nothing about a deleted message outlives it here.
- 388 messages with text are not windowed, with the reason counted: 140 direct messages whose recipient the source lost, and 248 to services or yourself. 3 windows are longer than the model's 256 tokens; only their start counts.
- **Two of the first tests passed for the wrong reason**, found by breaking the code on purpose: nothing checked that another model's vector for the same text is a miss (the exact failure the pin exists to prevent), and the "too long" test's long message shared a window with short ones. Both fixed before commit.

**M5.3 notes (built):**
- **The candidates are moments, and every pick says which one it stands for**: the first exchanges on record, the busiest four weeks, either side of each change M4 dated (the window holding the message M4 cited, and its neighbour further out), the most recent, and any place M3 kept. The labels are stored with the pick and checked — 284 of them on real data, all true — because M6 will tell the narrator what each window is, and a wrong label would be a wrong fact.
- **Picks take turns across moments.** The first version filled the spare places from all candidates at once, and the busiest stretch — which has by far the most — took 132 of 200. Taking turns gives each moment one pick before any gets a second: 64 / 67 / 74 / 51 / 24. When the moments run out before 8, the rest of the relationship fills in — otherwise a steady relationship with no changes would be read from its two ends and nothing between. On real data none ran out.
- **Within a turn, maximal marginal relevance.** "Relevance" is kept plain enough to check: words, up to a full window's worth (25; the real median is 23), halved when only one of you is in it. Novelty is one minus the cosine to the closest earlier pick, weighted 0.3. The effect, measured: picks average 0.16 similarity to each other, against 0.23 for the same number of the wordiest windows.
- **One relationship is flagged for review**, as advisory: its best window scores 0.38 — its conversations are short, and the selection can only be as full as they are.
- **`selections` holds a foreign key into M4's `relationships`** — the fifth derived table to point down a layer. So `shape`, and `graph`'s place extraction, now drop it before rebuilding what it stands on; the teardown test that failed four times before covered it from the first commit.
- **Three of the first tests passed for the wrong reason**, found by breaking the code on purpose: the group fixture had no window its person was absent from, so the filter that keeps them out was never exercised; no test put a change label on the wrong side; and the "one conversation" check's test also broke the counts, so the silence rule inside it was never tested alone. All three fixed before commit; 28 of 28 deliberate breakages now fail a test.

**Done when**
- [x] Full embed pass over your corpus completes on CPU and the runtime is recorded. **6.1 s for 4,313 windows** (2026-09-24), in `embedding_runs` with every later run.
- [x] Re-running after adding messages only embeds the new ones. A re-run embeds 0; tests show new messages re-embed only the (at most two) windows they change, plus any new conversation — and that a re-ingest, which renumbers every message, re-embeds nothing.
- [x] For 3 relationships, the selected windows are ones you'd have picked yourself. **Owner-confirmed 2026-11-06.**

**Gotchas**
- Lone texts ("lol", "ok") embed to noise. Windowing is what makes retrieval work here.
- Selection strategy matters more than index sophistication. Diversity beats raw top-k similarity.

---

## M6 — Citation-grounded narration

**Goal:** the local model cannot emit a sentence without attaching message IDs.

**Build**
- `narrate/prompt.py` — numbered messages in, strict `[sentence] {103,104}` out.
- `narrate/generate.py` — Ollama (Llama 3.1 8B or Qwen2.5 7B), temperature ≤0.3, **parse-and-reject loop**: malformed or citation-less output is retried, then dropped. Never accept an uncited sentence into the record.
- Persist `claim(id, person_id, text, cited_message_ids, model, prompt_version)`.

### Tasks

| # | Task | Deliverable | Done when |
|---|---|---|---|
| **M6.1** ✅ | Prompt + parser | `narrate/prompt.py`, `narrate/parse.py` | **Done.** The prompt is M5's windows as numbered messages and nothing else; its wording is held to a hash under its version. The parser keeps only sentences ending in numbers the model was shown, and rejects everything else with a reason. 12 of 12 deliberate breakages fail a test |
| **M6.2** ✅ | Generate + store | `narrate/llm.py` (pinned local model), `narrate/generate.py`, `narrate/verify.py`, `conscience narrate` (counts only), a `doctor` check | **Done, against a stand-in model.** Uncited and out-of-set claims cannot be stored: the parser refuses them, and so does the database (a CHECK and a trigger). 5 invariants, 3 reviews. 30 of 30 deliberate breakages fail a test |
| **M6.3** ✅ | Owner view | `narrate/display.py` — `conscience narrate --person NAME` (owner-run: shows text) | **Done.** Each kept sentence over the messages it cites, numbered as the model saw them; then every line it wrote and was not allowed to keep, with the reason. Needs no running model |
| **M6.4** ✅ | Real run | Ollama + `qwen3.5:9b` installed by the owner (2026-11-28; re-pinned from `qwen2.5:7b`, which had written nothing) | **Done 2026-11-28.** All 25 relationships narrated on this Mac in 3 min 23 s of asking: 29 attempts (3 retried), 151 lines written, **130 sentences kept**, 18 refused — 16 of them two sentences sharing one citation, 2 with more than one citation. Every M6 invariant holds. 1 to 7 sentences per relationship, median 6 |

**M6.1 notes (built):**
- **Citations use square brackets, `… [3, 5]`, not the braces sketched above.** The model is shown its messages numbered as `[3] you: …`; asking it to cite in a different bracket invites its likeliest mistake, copying the one it saw. One notation for both makes that drift the format itself.
- **Numbers are local to the prompt (1–40), not message ids.** Short numbers are harder to garble, and "cited a message it was never shown" becomes a range check. The mapping back to message ids is fixed when the prompt is built, not guessed after.
- **The prompt holds messages and nothing derived from them** — not M4's shape, not the moment M5 picked a window for. A label like "last before it went quiet" would invite a sentence that no message supports, and M7 would then be measuring the prompt's claims, not the model's.
- **The wording is versioned and hashed.** `VERSIONS` holds each prompt version's hash; a test fails if the text changes under an existing version. Every claim will record its version, so M7's numbers always name the prompt they measure.
- **The parser rejects, it never repairs.** A line is kept only if it is one statement (3+ words) ending in one bracket of numbers, every one of which was shown. A sentence with one bad number is rejected whole — keeping the good numbers would record a source list the model did not write. Rejections carry a reason (`uncited`, `unknown_citation`, `malformed`, and `preamble` for headings like "Summary:", so they are not counted as uncited claims). The only thing forgiven is layout: a leading bullet or list number.

**M6.2 notes (built):**
- **The model is pinned like M5's**: `qwen3.5:9b` whose manifest digest is `d63f830f28d5…` (re-pinned 2026-11-28 from `qwen2.5:7b`, before either had written a real sentence; Qwen3.5's out-loud reasoning is turned off with `think: false`, because left on it spent the whole answer budget thinking) — the ID `ollama list` shows. The same name with another digest is refused, because a later `ollama pull` would otherwise change every narration, and M7's numbers, with nothing to say so. Temperature 0.2, a fixed seed per attempt, and `num_ctx` raised to 8192: Ollama's default context is smaller, and it cuts an over-long prompt silently.
- **The client talks to 127.0.0.1 and nothing else.** It refuses any other host before sending anything, and ignores proxy settings — decided per request, since a test found that an opener built at import would have honoured a proxy set later.
- **"Every stored sentence cites what it was shown" is enforced twice.** The parser refuses anything else; the database refuses it too — a CHECK on `claims` rejects an empty citation list, and a trigger rejects any citation to a message outside that narration's `narration_messages`. No later code path can store an uncited claim, and `verify` confirms the guards still hold.
- **Retries are honest.** Up to 3 attempts, each with its own seed; the first clean one (every line a cited sentence, a stray heading aside) ends the asking. Otherwise the attempt with the most accepted sentences is kept. Every attempt's rejected lines are stored with their reasons — not only the kept attempt's — because the rate at which the model writes what it cannot cite is M7's finding.
- **Cached and resumable, like M5's embeddings.** A narration is keyed by exactly what was asked (prompt version, text, model) and committed as each relationship finishes; a re-run asks only where one of those changed, and removes narrations for relationships M5 no longer selects. Rebuilding M4 or M5 keeps narrations (each keeps the prompt it was asked, so it stays true to what the model saw) and `verify` flags any that are out of date; rebuilding M1 or M2 removes them, since message ids and people change.
- A stand-in HTTP server on loopback tests the real client under the network guard. Its first version took 35 seconds to start: Python's HTTP server looks up its own name by reverse DNS, which can hang on macOS.

**Done when** — all three are structural, so they hold for whatever model is asked; they were proven against a stand-in, and no real model has written a sentence yet (M6.4).
- [x] **100% of persisted sentences carry ≥1 parsed citation** — enforced by the parser, so this is structural, not measured. *Enforced twice: the parser, and a CHECK on `claims` that the database applies to any code path.*
- [x] Cited IDs are constrained to the IDs actually shown in that prompt; out-of-set IDs are rejected at parse time. *And by a trigger: a claim citing a message outside its prompt's `narration_messages` cannot be stored or updated.*
- [x] `prompt_version` is stored, so M7's numbers are attributable to a specific prompt. *And the wording is held to its version's hash, so a version cannot quietly mean two prompts.*

**The real run (2026-11-28):** on the snapshot of 2026-11-05. The refusals are the parser doing its job: the commonest mistake, 16 of 18, is two sentences under one closing citation, which would record one source list for two claims. 130 kept clears M7's bar of 100 scored sentences. Measured as counts and patterns only, without reading a sentence.

**Before the real run (2026-09-26):** all 25 real prompts build — 25 to 39 messages each, at most 3,041 characters, about 1,200 tokens even at a pessimistic estimate, against a context budget of 7,680. None will be cut. Measured by building them and counting, without sending them anywhere.

**Gotchas**
- Small models drift from output format over long generations. Short outputs, hard parsing, cheap retries.
- Resist post-hoc citation attachment. If the model didn't cite it, it isn't grounded — that's the finding, not a bug to paper over.

---

## M7 — Verification & groundedness measurement

**Goal:** the project's actual deliverable — an honest number for how much of this you can trust.

**Build**
- `verify/citations.py` — two tiers: (1) embedding similarity between sentence and each cited message; (2) a second local LLM call, `"does message X support claim Y? yes/no"`, for anything near the threshold.
- `verify/gold.py` — **hand-label 50–100 sentences yourself as supported/unsupported.** Calibrate the auto-verifier against these before reporting anything.
- `verify/report.py` — emits citation coverage, citation validity rate, ungrounded-claim rate, plus 3–5 real examples of caught fabrications.

Built as `conscience/ground/` rather than `verify/`: `conscience verify` already means "check the invariants", and one word for two reports is how the wrong one gets trusted.

### Tasks

Built ahead of the real narration (M6.4), against stand-in models and synthetic data, so the real run is one command and an afternoon of labelling.

| # | Task | Deliverable | Done when |
|---|---|---|---|
| **M7.1** ✅ | Tier 1 | `ground/evidence.py`, `ground/checks.py`, `ground/verify.py`, `conscience ground` (counts only) | **Done, against stand-ins.** Every kept sentence gets a check: its cosine to its cited messages, rendered exactly as the prompt showed them, and a verdict — under LOW unsupported, at HIGH or above supported, between them left for tier 2 and counted `undecided` until it answers. (HIGH dropped 2026-11-30: see the planted sentences below.) 3 invariants and a review, in `conscience verify` too. 17 of 17 deliberate breakages fail a test |
| **M7.2** ✅ | Tier 2 | `ground/judge.py`: a versioned yes/no question to the pinned local model, answers cached by what was asked | **Done, against a stand-in.** Every sentence is asked, the middle band takes its answer, the ends ignore it. Only a plain yes or no is an answer; anything else leaves the sentence undecided. A re-run asks nothing; a new model, question or source text asks again, only where it changed. Without the model, `ground` still runs tier 1 and says tier 2 was not asked. 13 of 13 deliberate breakages fail a test |
| **M7.3** ✅ | Gold labels | `ground/gold.py`, `conscience ground --label` (owner-run: shows text) | **Done.** One question per sentence — *do these messages show it?* — y / n / skip / undo / quit, each label saved as it is given. Blind to the verifier, in a fixed shuffle across relationships, resumable, and kept across every rebuild under the claim's stable key. `ground` and `verify` count labels and say how many are still needed. 14 of 14 deliberate breakages fail a test |
| **M7.4** ✅ | Calibrate + report | `ground/calibrate.py`, the report, `ground/display.py` — `conscience ground --examples` (owner-run) | **Done, against stand-ins.** With 50+ labels, the thresholds are fitted on one half and agreement is scored on the other, with its 95% interval, beside each tier alone; the report then gives the ungrounded rate, both milestone bars, and how many lines M6 refused before any check. `--examples` shows the catches and the disagreements. 20 of 20 deliberate breakages fail a test (a 21st is equivalent) |
| **M7.5** | Real run | `conscience ground` on the real narrations, then the owner's labels | **Run 2026-11-28; labelled.** 130 sentences checked, every M7 invariant holds. The owner labelled 129 and re-checked them: **0 not shown by their messages (95% interval 0–3%)**, the ungrounded rate M7 reports. The first pass marked 7 (5%); a second read judged all 7 fair, then briefly 2 others, then those too. The verifier does not reproduce it: below the 85% bar and below calling everything supported, so the report gives its flags as a count, not a rate; three ways of asking the judge all scored near a coin flip (see the trial result under M7.2). Written up in the README; the owner may revise labels again, and the numbers there are dated |

**M7.4 notes (built):**
- **Fitted on half, scored on the other.** Which half a label lands in is fixed by a hash of its claim's key — not chosen, so nothing can be moved to the flattering side, and new labels never reshuffle old ones. Agreement is reported only on the half the fit never saw, with a Wilson 95% interval: at 25 held-out labels, one answer is four points.
- **Fitted for balanced accuracy, not plain agreement (changed 2026-11-28, after the owner's first 94 labels).** Only 7 of those 94 were "not shown". A verifier calling everything supported agreed 93% of the time — past the 85% bar — while catching nothing, and a fit maximising plain agreement drifts toward exactly that. The fit now weighs the two kinds of label equally, and the report puts beside plain agreement: what calling everything supported would score, how many of the owner's "not shown" sentences were caught (with an interval: with four of them held out, it is wide), and how many "shown" ones were flagged by mistake. *Meets the bar* now also means beating the do-nothing verifier.
- **The owner's own rate is the first number**, shown whenever there are labels: of the sentences labelled, how many the owner said are not shown by their messages, with its interval. With every sentence labelled it needs no verifier at all; the verifier's job is to reproduce that judgement on sentences nobody labelled.
- **Undecided counts against the verifier.** A sentence it could not call is a disagreement with an owner who did; leaving the hard ones out would inflate the number.
- **Ties go to the judge.** Among thresholds that score the same, the widest middle band wins: similarity decides alone only where the labels show it does as well, because only the judge can see a sentence that inverts its sources.
- **Each tier is also scored alone**, on the same held-out labels: similarity with a single fitted cut, and the judge answering everything. That is the check on the judge being the narrator — if it is no better than similarity, the report shows it.
- **The headline is unsupported over all sentences checked**, undecided shown beside it, never folded in. Under it, the two milestone bars (85% agreement, 100 sentences) say *meets* or *BELOW*, and the narrator's refused lines — every attempt's, not only the kept one's — give the rate it wrote what it could not cite before any check began.
- **Labelling after `ground` is normal**, so a fit the current labels would not give is a review asking for a re-run, not a failure.

**M7.3 notes (built):**
- **The owner answers the verifier's question, not a different one.** "Do these messages show that this is true?" — not "is it true?" The owner knows things no message says; a sentence that is right about their life but not shown by its sources is still one the narrator made up, and labelling it "yes" would teach the calibration to excuse exactly that. The session says so before the first sentence.
- **Blind.** Nothing the verifier thought is shown — no similarity, no judge, no verdict. A label pulled toward the verifier's answer would make the agreement measured afterwards partly the verifier agreeing with itself. A test asserts none of it appears.
- **Shown as the narrator and the judge saw it**: the sentence, then its cited messages with the same numbers, speakers and cut.
- **A fixed shuffle**, keyed by each claim's hash, so the first fifty labels spread across relationships instead of exhausting the first person — and so stopping and resuming meets the same next sentence.
- **Kept forever, by key, and never pruned.** Labels are the owner's work. Each is filed under the claim's stable key and holds one word and a time, no text; a sentence narrated again, word for word from the same messages, finds its label waiting. Labels for sentences not currently narrated are counted as waiting, not used.
- **Labels can be gone back over** (`ground --labelled`, added 2026-11-28 when the owner wanted to re-check theirs): each labelled sentence again, with its messages and the label given, to keep, flip or delete — a deleted one is asked again by `--label`. `--only n` shows just the "not shown" ones. Still blind to the verifier; each change saved as it is made.
- **Saved as given.** Each answer commits on its own, so quitting, Ctrl-C or a crash loses nothing; a test watches the count rise from a second connection mid-session. `u` takes back the last label of the session and asks it again.

**M7.2 notes (built):**
- **Every sentence is asked, not only the middle band.** Which tier's answer counts is a matter of thresholds, and M7.4 fits those to the owner's labels; asking everything once means a new threshold never needs a new question, and the judge's agreement with the owner can be reported on its own.
- **Only `yes` or `no` is an answer** — case, a full stop and stray quotes forgiven, nothing more. "Yes, they planned dinner" is `unparsed`, and the sentence stays undecided: reading the first word would turn a hedge into a verdict.
- **The question is versioned and hashed** like the narration prompt (`judge-1`), and it shows the cited messages exactly as the narrator saw them, numbers included, plus the sentence. *Since PR #6, "as the narrator saw them" is kept, not rebuilt: `narration_messages` stores each number's speaker, text and date heading, so a re-cut window or an edited message cannot change it; and `ground` keeps its verdicts only if the sentences did not change while it asked.* Nothing else: not the other messages in the prompt, not the narration's other sentences.
- **Answers are cached by what was asked** — the sentence, its sources' own ids, the text the judge read, the question's version, the model — and, like M5's embeddings, kept across `ingest` and `resolve`. Only the one-word answer is stored, never the model's words, and answers about sentences that no longer exist are removed on the next run.
- **judge-2 (2026-11-28): the dates were missing.** The narrator saw each window under a date heading ("Sat 3 May 2025"); the judge, and the owner while labelling, saw the cited messages undated. On the owner's 129 labels judge-1 rejected 53% of the accepted sentences that mention a time, against 38% of those that do not. Cited messages now carry the heading of the window the prompt showed them in — the same layout in the judge's question, the labelling and review screens and `--examples` — and the version's hash covers that layout as well as the wording, since it changes what is asked. judge-1's hash still reproduces.
- **Judge trials** (`scripts/judge_trial.py`, `ground/trial.py`, 2026-11-28): other ways of asking, each scored alone against the owner's labels — all of them, since the judge has nothing fitted. A variant is a wording, a layout and whether it may reason first; its name carries a hash of all three, and its answers are cached beside the others' (the cache key is the evidence as laid out, not the question's wording). A trial asks only about labelled sentences and never prunes; nothing it does changes what `ground` asks. A winner is promoted by hand into `judge.CURRENT` under a new version.
- **Trial result (2026-11-29): no way of asking worked, so judge-2 stays.** On all 129 labels (7 "not shown", 122 "shown"): judge-2 as asked balanced **35%**, saying no to 0 of the 7 and to 36 of the 122; reworded to accept a fair summary (`fair`), **42%**, 1 of 7 and 37 of 122. Letting it reason first (`think`, 4,096 tokens) is ~37 s a sentence, so it was asked about the 7 plus 28 "shown": **48%**, 3 of 7 and 9 of 28, with 5 answers unparsed (judge-2 on the same 35: 30%; `fair`: 41%). Even counting every unparsed answer as right, `think` reaches 62% — a coin flip is 50%, the bar is 85%. The finding: this 9B model, judging its own sentences, cannot tell the owner's "not shown" from "shown". With 7 "not shown" labels every catch rate has an interval wider than the gap between variants. The verifier stays below the bar, and the report says so; the owner's own rate is the result M7 gives.
- **Re-scored on the owner's re-check (2026-11-29).** The owner went back over their labels and changed 9: all 7 "not shown" became "shown", and 2 "shown" became "not shown" — 127 and 2 now. Answers are cached, so re-scoring asked nothing: on all 129, judge-2 **61%** balanced (1 of 2, and 35 of 127 accepted sentences rejected), `fair` **60%** (1 of 2, 37 of 127); on the 2 plus 28 "shown", `think` **54%** (1 of 2, 9 of 28, 3 unparsed). With 2 "not shown" sentences no catch rate means anything (1 of 2 is 9%–91%); what is measurable is the false alarms, and every variant rejects over a quarter of what the owner accepts. The decision stands: judge-2 stays, the verifier is below the bar.
- **Second re-check (2026-11-29): every label is "shown".** With no "not shown" label, catching is untested and balanced accuracy has nothing to balance — the report and the trial table now say "untested" rather than print agreement on one kind as balanced accuracy, and call the thresholds arbitrary. What remains measurable is false alarms: judge-2 rejects 36 of 129 accepted sentences (28%, 20–35%), `fair` 38, `think` 12 of its 35 (5 unparsed). Testing whether any checker catches a made-up sentence now needs planted failures — narrations with known unsupported sentences — not more labels of these.
- **Planted sentences (2026-11-29): the judge works; the two tiers hide it.** With no "not shown" label, nothing measured whether the checker catches a made-up sentence. `conscience/demo/planted.py` plants them on the demo's scenes: 14 true sentences and 39 false, each wrong in one named way, checked exactly as `ground` checks. Similarity alone caught **0 of 39** — every falsehood is on topic. The judge alone caught **36 of 39** (92%, 80–97%) and rejected 3 of 14 true ones, 85% balanced; reworded (`fair`), **37 of 39** and 2 of 14, 90%. Both tiers together, as `ground` decides at 0.30/0.60, caught **6 of 39**: above 0.60, similarity calls a sentence supported before the judge's answer counts, and false sentences about the right topic sit there. On the owner's labels the fit set HIGH to 0.19, which hands even more to similarity. So the design's premise — high similarity can decide alone — is what fails, not the judge. Caveats: planted falsehoods are cleaner than the narrator's own; on the owner's real sentences the judge rejects 28% of accepted ones, against 14–21% of the planted true ones.
- **Re-run under the new rule (2026-11-30).** `ground` re-run on the owner's data: 0 new questions, all 130 answers reused. With only "shown" labels the fit switches similarity off (the sentinel cut, now reported as "switched off" rather than "-1.00"), so the judge decides all 130: held-out agreement **69% (57–79%)**, 20 of 64 shown sentences flagged; the old rule's 97% came from similarity accepting sentences before the judge could object. All 7 M7 invariants hold. **Why the judge disagrees with the owner**, measured without reading any sentence: its "no" rate rises with the share of a sentence's words absent from its cited messages (25–50%: 13%; 50–75%: 23%; 75–100%: 52%); rejected sentences cite a median of one message, accepted two; direct and group, dated and undated, are rejected alike. The three planted true sentences it rejects each add a small inference ("your talk" for "the talk"). A disagreement about strictness, not a fault in the checker. Also fixed: the wrong-tier test, which the HIGH cut's removal had left testing nothing (CI was red on cd768b2).
- **HIGH dropped (2026-11-30): the judge decides everything similarity does not reject.** The planted sentences showed the premise fail, so the HIGH cut is gone: under LOW a sentence is unsupported, and above it the judge's yes or no is the verdict (no plain answer, or no judge: `undecided`). The fit now chooses LOW alone, preferring the lowest among equal scores so the judge decides the most. On the planted sentences this changes nothing to measure: similarity alone at 0.45 rejected none of the 53, so all sit above 0.30 and both tiers now score as the judge alone does, **36 of 39** caught and 3 of 14 true ones rejected. The cost is on the owner's sentences: the judge rejects 36 of the 129 they accept (28%), and those are now flags rather than being waved through by similarity.
- **Re-measured after a rebuild (2026-12-25).** A fresh copy (19,320 messages) and every step run again. The narrator wrote 149 lines, 9 were refused and 139 kept (the other was in an attempt that wasn't used); almost every sentence was reworded, so of the 129 November labels 12 matched a sentence again (with its messages shown differently) and 117 wait for their words to come back. The owner labelled all 139 again, then reviewed each with `ground --labelled`: 134 kept, all "shown", 5 taken back. The first pass took 32 seconds and a kept label leaves no record, so the data can't show they were read. 0 of 134 not shown (0–3%). Held-out agreement **70% (59–79%)**, 22 of 74 shown sentences flagged; the judge alone rejects 37 of the 134 (28%). New: direct chats 8 of 54 rejected (15%), group 29 of 80 (36%), where November had them alike — a lead, since the sentences come from 25 relationships. The word-share bands were recomputed under one stated definition (words absent from the cited messages, speaker names included), which on the November labels gives 10 / 23 / 53% against the published 13 / 23 / 52%: the script behind those was never kept.
- **The judge is the narrator.** Same pinned model, so it may be lenient on its own writing. That is not hidden: the owner's labels are the check on it, and the report gives the judge's agreement with them alone, beside the two tiers together.

**M7.1 notes (built):**
- **A sentence is checked against what the narrator saw, not what is stored.** The same number, the same speaker ("you", their name, someone else's), the same 300-character cut. A test holds every cited line to the prompt's own line, for a named and an unnamed person.
- **A claim's key is the sentence and the source's own ids for what it cites** — never message ids, which every `ingest` hands out afresh. The owner's labels (M7.3) attach to that key, so they survive a rebuild; a test renumbers every message and the keys do not move. *Since PR #6 (2026-12-03), a label is filed with a fingerprint of the evidence it was given on (`gold_answers`, no text; one label per showing, so the same words shown two ways are two questions): on a sentence whose messages read differently it comes up again in `--label`, and it waits while its sentence awaits narrating again. A label from before fingerprints is kept only where its evidence can be vouched for (its narration no newer than the label, its prompt unchanged since); on the owner's data all 129 were. Label and fingerprint are written in one transaction, and a label applies only to the sentence showing its evidence.*
- **Similarity only rejects.** Close in meaning is necessary for support, not sufficient: "you grew close" and "you drifted apart" are about the same thing. As built, high similarity called a sentence supported above HIGH and only the band between went to the judge; since 2026-11-30 there is no HIGH, and the judge decides everything at or above LOW. LOW (0.30) is provisional, and the report says so on every line that depends on it, until the owner's labels replace it.
- **A check goes with its sentence.** `claim_checks` holds a foreign key into `claims` with `ON DELETE CASCADE`: when `narrate` asks again and replaces a relationship's sentences, their checks go too, and `verify` reports the new ones as not yet checked rather than wearing the old verdicts. `resolve` and `ingest` drop the layer whole, like every layer above M2.

**Done when**
- [ ] **Not met (2026-11-29); accepted as not met (2026-11-30).** Auto-verifier agrees with your hand labels **≥85%** of the time. Report that agreement number alongside the results — an uncalibrated verifier measures nothing. *Under the current rule it agrees 69% (57–79%), flagging 20 of 64 held-out sentences the owner accepts. Owner's decision: the owner's labels are the result, and the README says the checker does not work on these sentences. Still open, deferred by choice: re-check the sentences that go furthest beyond their single cited message — if some are truly not shown, catching can finally be measured and this box becomes winnable.*
- [x] ≥100 generated sentences scored end to end. 130 checked, 129 labelled by the owner (2026-11-28).
- [x] README states the ungrounded-claim rate with its methodology and its examples, including the failures. *0 of 129 by the owner's labels (0–3%), how they were made, a made-up sentence caught on the demo, and the checker's own failure on the owner's sentences with its numbers (2026-11-30). The owner's data had no made-up sentence to show, so the caught example is from the demo.*

**Gotchas**
- Embedding similarity catches topical drift but misses *inverted* claims ("you two grew close" vs. messages showing the opposite). That's why tier 2 exists.
- A verifier you never validated is worse than no verifier — it converts an unknown into a false claim of rigor.
- Publish the unflattering number. It's more interesting than the prose, and it's the question a product in this space lives or dies on.

---

## M8 — Visualization

**Goal:** the demo lands in 30 seconds.

**Build**
- Force-directed graph (D3 or Cosmograph), nodes sized by message volume, edges weighted by co-occurrence.
- Timeline scrubber that fades nodes/edges by date — this is what makes M4's shapes *visible* rather than tabular.
- Node click → M6 blurb with citations rendered as clickable message previews.
- Served from a local static file reading an exported JSON. No CDN links — vendor the libraries.

**Done when**
- [x] Scrubbing across a known gap visibly shows a relationship fading and returning. *On the demo (2026-12-01): Sam's line climbs to full, sits at zero through his 60 quiet weeks, and climbs again (`tests/test_visual.py`), and headless Chrome screenshots show it. On the owner's own data it is theirs to look at.*
- [x] Every citation in the panel opens the real message text. *Each citation's text is the cited message's, as the prompt showed it, capitals and punctuation included (tested); in headless Chrome, `#node=…&cites=open` opens them all.*
- [x] Loads with wifi off. *Nothing to load: the page names no file outside its folder and no URL (tested), its content policy forbids fetching, and it ran from disk in headless Chrome. The wifi-off recording will show it too.*

**M8 notes (built):**
- **No library at all, rather than a vendored one.** The graph has a few dozen nodes; a force layout (Fruchterman–Reingold, then a pass that keeps labels apart) is 80 lines of plain JavaScript. Nothing to download, pin or audit, and nothing that could fetch.
- **No server, not even on loopback.** The data goes in as `data.js` (`window.CONSCIENCE = …`) beside the page, so it opens from `file://`; a JSON file would need a server, since browsers block reading files from a file page.
- **The fades are computed in Python**, not in the browser: activity per week for every person, place and line, so the "fading and returning" box is a test, not a screenshot. A person's node takes the more active of their one-on-one and group chats; a line between you and them follows the one-on-one only; a group line follows the quieter of the two people.
- **Message text never becomes markup.** Every string goes in through `textContent`; a test fails the build if the script ever uses `innerHTML` or its relatives. A message reading `<script>` shows as those characters.
- **It holds message text**, so it is written to the data folder with owner-only permissions, and the command prints counts and the path only.

**Gotchas**
- A CDN `<script>` tag silently breaks invariant #1. Vendor everything.
- Least intellectually interesting, highest demo leverage. Time-box it.

---

## M9 — Proof & packaging

**Goal:** the privacy claim is demonstrated, not asserted.

**Done when**
- [ ] Wifi off, full pipeline start to finish, screen-recorded. Linked in the README.
- [x] The whole pipeline runs offline in the test suite (2026-11-29): `tests/test_demo.py` runs `ingest` to `verify` in-process on the demo history, under the network guard, with a hook recording any attempt to reach another machine — including ones the guard stopped and the caller swallowed. None.
- [x] README documents the two genuine engineering problems (attributedBody, dual epochs), the groundedness number with methodology, and the verifier's agreement rate (2026-11-29).
- [x] Fresh-clone run against a synthetic fixture DB works without your personal data (2026-11-29): `scripts/demo.py` builds a made-up history and runs every step through the CLI; CI did exactly that after the tests until the workflow was removed (2026-12-04), and now it is run by hand.

**M9 notes (built):**
- **The network-log proof** (`scripts/netlog.py`, 2026-11-30): while a command runs, `nettop` logs every connection on the machine — sockets and the user-space channels of Apple's networking framework, each with its owner and the process it was made on behalf of — and `lsof` samples the sockets in the run's own file tables. Only the run's rows, the model server's and those made on their behalf are kept. It must show it can see: on the demo with the model it caught 26 connections to 127.0.0.1:11434, and `--control`'s attempt at 192.0.2.1 was flagged. Result: nothing outside, twice. CI ran it over the demo and over an embedder held open for 30 s until the workflow was removed (2026-12-04); now it is run by hand (`uv run python scripts/netlog.py --control`).
- **It found a leak the guard could not.** ONNX Runtime 1.30's macOS build bundles Microsoft's telemetry client (1DS) and posted usage events to `mobile.events.data.microsoft.com` from every process that embedded text — `retrieve` and `ground`, on the owner's real runs too — about 10 KB each way, through Apple's framework: not a Python socket, so the guard never saw it, and no file descriptor, so `lsof` did not either. The first logs blamed it on the wrong process, so the parser was hardened before it was believed, then the `arch` column (`ch`, a channel) and `epid` showed the Python process itself opening it. Reproduced alone: raw ONNX Runtime reached Microsoft 3 of 3 times; with `ORT_DISABLE_TELEMETRY` and `disable_telemetry_events()` set by the embedder, 0 of 4. `test_dependencies.py` could not have caught it: the SDK is compiled into the library's binary, not a package in `uv.lock`.
- **And the model server's (2026-12-01).** Run with its defaults, Ollama's server opened HTTPS connections to a Google Cloud address (ollama.com's cloud features; its log says `Ollama cloud disabled: false`), and the app logs an hourly update checker; it had updated itself from 0.40.16 to 0.40.19. Started inside the watched window, the default server failed the check; with `OLLAMA_NO_CLOUD=1` and no app, the same run passed (21 model connections, nothing outside). The setup hint, setup step 9 (now in `docs/setup.md`) and `scripts/offline_demo.sh` now start it that way. The model's own digest is pinned, so the server updating did not change the model.
- **The wifi-off run is scripted** (`scripts/offline_demo.sh`): it shows the Mac offline and refuses otherwise, starts its own cloud-off server, runs every step on the demo under netlog (the pinned model required: without it the run fails instead of skipping narrate and ground or grounding by similarity alone, and opens no page), opens the page and stops the server. Tried online with `--anyway`: PASS. The recording itself is the owner's.
- **And one the launcher makes.** `uv run` re-checks the spaCy model's download URL with GitHub before running, whenever its cache entry is stale: conscience makes no connection, but the command a user types does. `uv run --offline` (or `UV_OFFLINE=1`) after the first `uv sync` stops it; the README says so, and CI's watched runs used it.
- **The demo history** (`conscience/demo/history.py`): three years of texts with six made-up people, one relationship of each shape (steady ×2, faded, new, reawakened, seasonal), a person on a phone and an email that Contacts links, an unnamed number, a code sender, a group chat, three cities said 3+ times each — and the real chat.db's two encoding problems: dates in seconds before 2024, text only in `attributedBody` for about a third of 2025. Every number is in the 555-01xx range reserved for fiction. On it, every shape reads as written and every invariant holds; `retrieve` and everything before it run in about 3 seconds.
- **The script never writes over real data**: it refuses the real data folder and any folder it did not make (it leaves a `DEMO` marker), and each run starts from the snapshot.
- **The narrator made things up on the demo.** With the real model (2026-11-29), 49 sentences about 7 relationships; one narration turned Maya's climbing-gym messages into "a hiking trip for the long weekend" and "asked you to bring the tent". Both were flagged. That is the first made-up sentence with nothing private in it, so it can be shown.

---

## Gates

Do not start the next stage until these hold:

- **After M2:** top-20 contacts hand-verified. Everything downstream inherits these errors.
- **After M4:** something interesting is visible with zero LLM involvement. If nothing is, the data or the ingestion is wrong — fix that before adding a model on top.
- **After M7:** the number is calibrated and honest, including when it's bad.
