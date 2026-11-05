# Repository audit and fixes — November 5, 2026

All nine findings have been fixed, with a separate implementation commit for each on `main`:

| Finding | Fix | Commit |
|---|---|---|
| 1 | Check the resolved database filename and its destination in doctor | `018a6b9` |
| 2 | Count and skip group messages whose room is unknown; align verification | `bddf9d3` |
| 3 | Select each text hash once, allowing fewer than eight distinct picks | `30e87e1` |
| 4 | Reject internal sentence endings and regenerate invalid cached claims | `eb81dd5` |
| 5 | Owner-only data, snapshots and template permissions; reject sidecar symlinks | `7027af2` |
| 6 | Require integer citations, atomically replace old triggers, revalidate caches | `fead6b4` |
| 7 | Reserve witnesses from both participants in one room and verify them | `3c879e8` |
| 8 | Fingerprint consumed Contacts and overrides; detect changes and roll back races | `4926112` |
| 9 | Compare candidates against each chosen window, using linear working storage | This commit |

Regression tests cover all findings, including a 20,000-window selection. The changes were tested with synthetic data; the owner's personal pipeline was not run. For existing installations, file permissions tighten when the database is opened / snapshots are refreshed, and old narration guards upgrade when `narrate` runs. `doctor` requests one `resolve` run for older databases lacking input fingerprints.

Final validation: **753 passed in 59.31 seconds** (`uv run pytest -q`), up from the original 705 tests.

Additional problems found and handled during implementation:

- Old cached multi-sentence or invalid-citation claims could survive a parser/guard upgrade. Cache reuse now validates the stored statements and citations, and invalid entries are regenerated.
- `CREATE TRIGGER IF NOT EXISTS` would leave older, permissive trigger bodies installed. Narration initialization now replaces the guards inside a transaction.
- SQLite journal/WAL/shared-memory filenames could themselves be symlinks. Database opening refuses them before SQLite accesses them.
- Contacts or overrides could change during resolution. Input fingerprints are checked again before commit; a change rolls back all M2 stages.

The original audit below describes the pre-fix behavior at `ab8cbb9`. Its temporary reproduction script asserts that old behavior and is superseded by the regression tests now committed in `tests/`.

---

Audited commit: `ab8cbb9`. Scope: the Python implementation, shell scripts, tests, dependency/configuration files, CI workflow, and project documentation at that commit. All reproductions used synthetic data in temporary directories; the owner's message history, Contacts snapshots, overrides, and local model were not inspected or exercised.

**Result:** eight reproduced correctness/privacy issues, plus one scaling risk confirmed by code inspection. The existing suite passes: **705 passed in 65.88 seconds** (`uv run pytest -q`). Passing that suite does not cover the cases below.

P1 means a high-priority privacy or pipeline-blocking issue. P2 means a correctness, privacy-hardening, or reliability issue with narrower preconditions. These are potential exposure paths, not evidence that anyone's data has actually left this machine.

## 1. P1 — A database-file symlink bypasses the cloud-storage safeguard

**Location:** `memgraph/db.py:85–88` (`open_memory`).

Only `path.parent` is checked by `ensure_local`. SQLite then opens `path` itself and follows a symlink at that final component. A local directory containing `memory.db -> .../Library/CloudStorage/provider/actual.db` therefore passes the check and writes all derived message text to the synced destination.

**Reproduced:** `synced_location(link)` correctly classified the complete path as synced, while `open_memory(link)` nevertheless created and populated the target database. No real provider directory was used.

**Project impact:** every command using `open_memory` inherits this bypass, including ingestion. A real cloud sync client could upload the resulting history.

**Fix direction:** validate the resolved database file path before opening it, and decide whether symlink database files should be refused entirely. Add a regression case for a symlink at the filename, in addition to the existing directory-symlink tests. Have `doctor` inspect the actual database destination too.

## 2. P1 — One unlinked group message aborts all retrieval

**Location:** `memgraph/retrieve/windows.py:112–114`, with the schema checks at lines 55–56 and insertion at lines 166–179. The source explicitly permits this case at `memgraph/sources/imessage.py:240–247`.

M1 can retain a group message whose room name no longer resolves to a chat: `chat_kind='group'`, `chat_link='unlinked'`, `chat_id=NULL`. `_streams` places it in the stream `('group', None)`. `_insert` then violates the windows constraint requiring a non-null chat ID for group windows.

**Reproduced:** one such message with ordinary text caused `build_windows` to raise `sqlite3.IntegrityError`. This is valid upstream data, not a manually corrupted database.

**Project impact:** the entire M5 build rolls back; the owner cannot finish retrieval or generate new narrations for any relationship until the row is handled. Direct-message orphans already have an explicit skip path; group orphans do not.

**Fix direction:** skip and count group messages whose room cannot be established, or preserve a reliable room identity upstream. Do not combine unrelated orphaned rooms into one conversation. Update the retrieval coverage verifier to agree with the chosen policy.

## 3. P2 — Selection can choose identical text repeatedly, then fail its own verifier

**Location:** `memgraph/retrieve/select.py:143–183`; conflicting verifier: `memgraph/retrieve/verify.py:149–161`.

The selector excludes already-chosen window IDs, but distinct windows can carry exactly the same text hash. Similarity is only a score penalty, and the selector keeps filling to eight windows. The verifier separately treats multiple selected windows with the same text hash as an invariant failure.

**Reproduced:** a valid 15-week direct relationship with the same four-message exchange each week produced eight selections containing **one distinct text hash**. Verification returned `0 from another relationship, 1 picked twice`.

**Project impact:** `memgraph retrieve` can report failure on valid repetitive conversations after committing the selections. Narration can still consume these selections, giving repeated content most or all of its context budget. Re-running retrieval repeats the failure.

**Fix direction:** reconcile the selector and verifier. Either enforce text-level uniqueness and accept fewer than eight windows, preserving the important occurrence/anchor metadata, or explicitly support repeated wording at different dates and revise the invariant. Add a repetitive-history integration test.

## 4. P2 — The sentence parser accepts multiple sentences with one trailing citation

**Location:** `memgraph/narrate/parse.py:52–61`, and the `_CITED` expression at line 25.

The parser validates a line, not a sentence. Its text pattern allows arbitrary full stops and sentence boundaries before the single trailing citation bracket.

**Reproduced:** `You planned dinner together. You later bought a house together. [1]` is accepted as one `Sentence` with no rejections. The first sentence has no citation ending it, and two sentences are counted as one accepted claim.

**Project impact:** the stated structural guarantee that every sentence ends with its own citation does not hold. Claim counts and later groundedness measurements can be wrong even before semantic verification enters the picture. This is distinct from the already-documented fact that a syntactically valid citation may not support a claim.

**Fix direction:** define and enforce sentence boundaries or use structured one-claim output with validated text fields. Reject multi-sentence lines without attaching or inventing citations. Cover abbreviations, decimals, and ordinary punctuation in the regression cases.

## 5. P2 — Derived data and snapshots are created with permissive read permissions

**Location:** `memgraph/db.py:87–88`; `scripts/snapshot.sh:55–58` and `145–146`.

The application relies on the caller's umask. With the common `022` setting, the data directory is `0755` and `memory.db` is `0644`. Snapshot installation removes write bits but does not remove group/other read permissions. The temporary staging directory is private, but its `out` directory is moved out of that private wrapper when installed.

**Reproduced:** `open_memory` created a `0755` directory and a `0644` database under umask `022`. Synthetic snapshot output also had publicly readable files/directories after installation.

**Project impact:** other local users/processes able to traverse the enclosing directories can read the copied messages and Contacts data without the original databases' access restrictions. This is conditional on ancestor permissions; a private home directory can prevent traversal. It is a local exposure, not an observed network leak.

**Fix direction:** create the sensitive data directory with `0700`, databases/overrides with `0600`, and read-only snapshots with `0400` inside owner-only directories. Address existing installations as well as newly created files, including SQLite sidecar access.

## 6. P2 — Database citation guards accept `[null]` as a citation list

**Location:** `memgraph/narrate/generate.py:87–104`.

The array CHECK requires nonempty valid JSON, but not integer elements. Both citation triggers use `j.value NOT IN (...)`. SQL NULL does not make that predicate true, so a JSON null element evades the trigger.

**Reproduced:** after generating a valid synthetic narration, `UPDATE claims SET cited_message_ids='[null]' ...` succeeded. The `check_every_claim_is_cited` invariant passed that row; the separate `check_citations_were_shown` invariant correctly detected it.

**Project impact:** the database does not provide the advertised independent guarantee that every stored claim cites an actual shown message. The current parser does not emit null, so this is a storage-contract hole affecting alternative writers or future code, rather than a normal current generation path. The owner-facing display also assumes every element resolves to a message.

**Fix direction:** require integer JSON elements and use a null-safe `NOT EXISTS` membership test for both insert and update. Add insert/update cases for null, booleans, strings, arrays, and objects, while preserving the verifier's independent check.

## 7. P2 — Co-presence citations can omit all evidence from one participant

**Location:** `memgraph/graph/build.py:104–123`, using `sample` at lines 29–39.

Messages from both endpoints are concatenated and then sampled uniformly by position. That bounds the sample, but does not guarantee it includes a message authored by each participant.

**Reproduced:** Ada posted 100 messages in a room and Bob posted once just after its first message. The Ada–Bob edge's 20 evidence IDs were all Ada's messages; Bob's sole message was absent. All graph invariants still passed.

**Project impact:** the stored citation set cannot establish the edge's stated fact that both people posted in the room. The relationship itself was correctly discovered, but a consumer following its citations cannot verify it. This undermines the graph's evidence contract and future citation previews.

**Fix direction:** reserve evidence from both endpoints, ideally from the same supporting room, before filling the rest of the sample. Verify author and room coverage for co-presence edges rather than only checking that message IDs exist.

## 8. P2 — Snapshot freshness ignores Contacts-only changes

**Location:** `memgraph/doctor.py:225–258`; snapshot manifest: `scripts/snapshot.sh:131–142`.

The freshness check compares the stored ingestion hash only with the snapshot's `chat_db.sha256`. Contacts databases have a count in the manifest, but no content fingerprints tied to a resolution run. A changed contact card can alter names, identity merges, organization classification, and every derived relationship while leaving this check satisfied.

**Reproduced with the actual snapshot script:** snapshot synthetic Messages and Contacts, ingest and resolve them, change a contact name, then snapshot again without changing Messages. The chat hash stayed identical, `check_memory_db_current().ok` remained true, and `persons` still contained the old name. Adding/changing a handle on that card has the same tracking gap.

**Project impact:** `doctor` can report the derived database as current while identity resolution describes an older Contacts snapshot. No source corruption or external data is required.

**Fix direction:** fingerprint Contacts inputs and record the fingerprints consumed by `resolve`; check them independently of the ingestion hash. Tracking the consumed overrides file would similarly make owner corrections auditable.

## 9. P2 scaling risk — Retrieval allocates a quadratic similarity matrix

**Location:** `memgraph/retrieve/select.py:143–147` and `160–162`; matrix construction: `memgraph/retrieve/index.py:43–45`.

The pool includes every candidate window for a relationship, including the `everything` fallback. `index.similarity(pool, pool)` allocates an N×N float32 matrix even though only eight windows are selected. At 20,000 candidate windows that output alone is 1.6 GB; at 50,000 it is 10 GB, in addition to embeddings and temporary arrays. The operation repeats for each relationship.

**Validation:** confirmed directly from the matrix multiplication and the unbounded candidate pool. No large allocation or out-of-memory stress test was performed.

**Project impact:** longer histories can exhaust memory or stall the entire retrieval command. This is a scaling defect, not evidence of an accumulating memory leak or a claim that the current owner's corpus already exceeds available memory.

**Fix direction:** maintain maximum similarity against chosen windows and compute one candidate-to-chosen vector per pick. That requires O(N×K) comparisons and O(N) working storage for K=8, without materializing all pairwise similarities.

## Validation and limitations

- Existing test suite: `705 passed`; no application tests were edited.
- Eight additional cases reproduced in a separate synthetic-data script: `/tmp/memgraph-audit-2026-11-05/reproduce.py`. Run from the repo with `uv run python /tmp/memgraph-audit-2026-11-05/reproduce.py`. Its assertions confirm the buggy behavior observed during this audit; they are not post-fix acceptance tests. `/tmp` may be cleared by the operating system.
- No credentials matching the private-key/common-token patterns searched were found in the current non-environment working files. This was a limited pattern scan, not a full historical Git or dependency-vulnerability audit.
- No actual off-machine transfer was demonstrated. The existing Python-socket guard's native-library/subprocess limitations, missing real-model run, semantic groundedness work (M7), and full offline proof (M9) are already documented project limitations, not newly discovered failures.
- The real personal databases and Ollama model were not used. This report does not claim that the synthetic triggers are present in the owner's current history or that the audit proves the absence of further bugs.
