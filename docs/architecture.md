# Architecture

How conscience turns a message history into cited narration, and what keeps each step honest. For where each piece lives in the repo, see [structure.md](structure.md). For what was measured at each step, see [milestone.md](milestone.md).

## Design principles

1. **Nothing leaves the machine, checked from both sides.** Inside, every step runs under a network guard (`conscience/netguard.py`): a Python connection, datagram or DNS lookup to anything other than loopback raises. Outside, `scripts/netlog.py` watches a run with the operating system's own tools (`nettop`, `lsof`), which also see native libraries that bypass Python. A capture that didn't work counts as inconclusive, never as a clean run. That's how ONNX Runtime's built-in telemetry to Microsoft was found and switched off, and how Ollama's server was found reaching ollama.com unless started with `OLLAMA_NO_CLOUD=1`. The only server is the local model, on 127.0.0.1, and before it is asked anything the process on its port must be the owner's own `ollama serve` started with `OLLAMA_NO_CLOUD=1` (`narrate/llm.py`, `confirm_private`). The only download is the embedding model's two files, fetched once by a script and checked against pinned hashes. After the first `uv sync`, run with `uv run --offline`, or uv re-checks the spaCy model's URL with GitHub.
2. **The live database is never touched.** `scripts/snapshot.sh` copies `chat.db` (with its write-ahead log) and the Contacts databases into a read-only snapshot. Everything reads that copy, opened in SQLite's read-only mode.
3. **Every claim carries its evidence.** Graph edges, changepoints, picked windows and narrated sentences all store the message ids behind them. A narrated sentence without a citation is refused, and so is one citing a message its prompt never showed.
4. **Checks are part of the build, not an afterthought.** Every stage has a `verify` module. Invariants fail the run; judgement calls become reviews for the owner. `conscience verify` runs all of them.
5. **Counts by default; text only on request.** Pipeline commands print counts. Anything that prints message text, names or places is a separate, owner-run command (`--person`, `--label`, `--examples`, `spot-check`, `places`, and the scripts).
6. **Measure, then report, including when it's bad.** A number that wasn't checked against the owner, or against known answers, is reported as provisional or as a count, never as a rate.

## Data flow

```mermaid
graph LR
  A[chat.db + Contacts] -->|snapshot.sh| B[read-only snapshot]
  B -->|M1 ingest| C[messages]
  C -->|M2 resolve| D[people]
  D -->|M3 graph| E[nodes + edges + places]
  D -->|M4 shape| F[weekly series + shapes]
  F -->|M5 retrieve| G[windows + picks]
  G -->|M6 narrate| H[cited sentences]
  H -->|M7 ground| I[checks + rate]
```

Everything after the snapshot lives in one SQLite file, `memory.db`, in the data folder (`~/Library/Application Support/conscience/`, or `CONSCIENCE_DATA_DIR`). That folder sits outside the repo and is refused if it's cloud-synced, because a synced folder would upload the message history.

Each stage reads the tables of the stages before it and writes its own. Re-running a stage rebuilds its tables in one transaction and drops everything downstream (`conscience/derived.py` lists the teardown order), so stale results can't survive under new inputs. A few tables are kept across rebuilds because they hold work that's expensive or can't be redone: embedding vectors (keyed by the text they embed), the judge's answers (keyed by what was asked), and the owner's labels (keyed by the sentence and the sources' own ids, never by message ids, which every `ingest` hands out afresh).

## The stages

| Stage | Command | Reads | Writes | What it does |
|---|---|---|---|---|
| M1 | `ingest` | snapshot | `messages`, `chats`, `chat_members`, `handles`, `ingest_misses`, `ingest_runs` | Recovers text from `attributedBody`, reads both date encodings, drops tapbacks and system items, tags each message direct or group, and re-links messages that lost their chat. Behind a source interface (`sources/base.py`), so another message source would be one new file. |
| M2 | `resolve` | `messages`, Contacts snapshot, `overrides.toml` | `persons`, `person_handles`, `contacts`, `merge_suggestions`, … | Normalizes every handle (phone, email, short code), links handles through Contacts, and builds one person per human. Merges that Contacts can't confirm are suggested with evidence, never made. The owner's corrections go in `overrides.toml`. |
| M3 | `graph` | people, messages | `nodes`, `edges`, `place_candidates`, `place_mentions`, `place_coords`, `place_options`, `place_lookup`, `graph_gaps` | People and places as nodes. Direct messages and shared group chats are separate edge types and never added together. Places come from a local spaCy model and are filtered hard. Where your side of a conversation was lost, a gap is recorded rather than an absent edge. |
| M4 | `shape` | people, messages | `relationship_weeks`, `shapes`, `changepoints` | Weekly activity per relationship, empty weeks included. A changepoint detector reads each one as steady, faded, new, reawakened or seasonal, and dates every change with the messages either side. No model involved. |
| M5 | `retrieve` | messages, shapes | `windows`, `window_messages`, `selections` | Cuts conversations into windows of a few messages and embeds them with all-MiniLM-L6-v2 on the CPU (ONNX). Then picks 8 per relationship: the first exchanges, the busiest stretch, either side of each change, the latest, and places. |
| M6 | `narrate` | picks | `narrations`, `claims`, `narration_messages`, … | Sends the picked windows, numbered and dated, to the pinned local model (Qwen3.5 9B via Ollama, thinking off, fixed seed). Keeps only lines that cite numbers it was shown, with up to 3 attempts, and records every refusal; keeps each numbered line as it was shown, for M7. |
| M7 | `ground` | claims | `claim_checks`, `ground_runs` | Checks every sentence against its cited messages: embedding similarity (tier 1), then a yes/no question to the same model (tier 2). With 50+ owner labels, fits thresholds on half and scores on the other half. Reports the owner's own rate first. |

## Verification

Three kinds of check, each with a different job:

- **Invariants** (`*/verify.py`, run by each command and by `conscience verify`): things that must be true of the data, such as every message attributed, every edge's weight matching M2's counts, every citation a message the prompt showed, and every verdict following from its inputs. A failure fails the run.
- **Owner checks** (owner-run commands): what only the owner can judge, such as whether the top 20 people are each one human, whether shapes match memory, and whether a sentence is shown by its messages. These are recorded in milestone.md as confirmed or not.
- **Known answers** (`conscience/demo/`): a made-up three-year history in which each relationship is written to have a known shape, and 53 sentences planted on its scenes, 39 of them false in a named way. These measure what real data can't, for example whether the checker catches a made-up sentence when none of the owner's sentences are made up.

## Where a model is used

| Model | Where | Pinned how | Download |
|---|---|---|---|
| spaCy `en_core_web_sm` | M3, place names | locked wheel in `uv.lock` | with `uv sync` |
| all-MiniLM-L6-v2 (ONNX) | M5 windows, M7 tier 1 | revision and file hashes in `retrieve/model.py` | once, `scripts/fetch_model.py` |
| Qwen3.5 9B via Ollama | M6 narration, M7 tier 2 | model name and build digest in `narrate/llm.py` | once, `ollama pull` |

M3 also uses a list of the world's places, which is data and not a model: pinned by hash in `graph/gazetteer.py`, downloaded once by `scripts/fetch_places.py`.

The narrator and the judge are the same model. That's a known weakness, so the judge is scored only against the owner's labels and against planted sentences, never trusted on its own.

## What M7 found about its own design

Similarity measures whether a sentence is about the same thing as its sources, not whether it's true. On the planted sentences it caught none of the 39 falsehoods, while the judge alone caught 36. Letting similarity above a high cut decide before the judge did kept all but 6 of those catches from counting. So the rule was changed (2026-11-30): similarity can only reject, below its low cut, and the judge decides everything else. On the owner's labels the checker then agrees with them 69% of the time on the half it never saw, and flags 20 of 64 sentences they accepted. The 85% bar is accepted as not met; see M7 in milestone.md.

## The visual (M8)

`conscience visual` writes a static page into the data folder: the files in `conscience/visual/page/`, `data.js`, the export, and `messages.js`, the message explorer's index. It opens from disk with no server, no library and no fetch (its content policy forbids one). `visual/export.py` works out, per week, the activity of every person, place and line (the share of the last 8 weeks with a message), so the scrubber's fades come from Python that tests can hold. The panel's citations are M7's evidence, laid out as the prompt showed them. All message text reaches the page through `textContent`, never as markup. The page's files are written only into a real folder, never through a link: if `visual/` or any of the files is a symlink or a hard link (say, into a synced folder), nothing is written and the command says which. The folder opened must be the folder checked (same device and inode), and wherever it really is must not be synced. Not covered: someone who can already rename folders inside the data folder (and so read `memory.db`) could, at the right moment, redirect the page to another local folder.

The page opens on a globe (`globe.js`), drawn on canvases with no library. Each place's position comes from the export, and so from the place list on this Mac, never from a map service. A page opened from disk may not read the pixels of an image file beside it, so the Earth's picture is inside a script (`earth.js`) and is unpacked in the page. `places.js` lists every place, on the globe or not, and turns the globe through two calls, `turnTo` and `clear`. The globe and the graph are two views of one window (`view.js`), over the same stars. `flight.js` animates the way there and, played backwards, the way back, and `dock.js` moves the globe, never a copy, into a frame beside the graph. The globe stops drawing when its view is hidden, everything stops when the tab is hidden, and the globe and stars hold still if the system asks for less motion.

### The message explorer

The page's Messages view searches and reads the whole history. That is far more than the graph shows, so it is opt-in: only `conscience visual --messages` writes it. Then `visual/explore.py` writes `messages.js`, which lists every person (with their handles) and every conversation, and `messages-NNNN.js`, which hold the messages, 5,000 to a file, in conversation order. Without the flag, `messages.js` says there are none and any chunk an earlier run left is deleted, so leaving the flag off takes the history back out of the folder. Each chunk is written like the other files: owner-only, refused through a link, ASCII-escaped. Every export is a generation of its own, named in `data.js`, `messages.js` and each chunk, and the chunks are written before the index that names them. A page left open while the page is written again would otherwise read the new chunks by its old index, so a citation could open another message: instead it refuses a chunk of another generation, or one that is gone, and asks to be reloaded. A reload that catches `data.js` and `messages.js` from two exports says the same.

A conversation is a chat as the source recorded it. Messages the source left without one keep that distinction: a direct one is filed under its counterpart's handle, a group one under "group messages without a chat", and one you sent with no recipient under that. A handle no one was resolved to stays a handle. Who a message is with is `person_messages`' answer, so picking a person returns what `scripts/messages.py --person` does. The filters live in `conscience/messages.py`, which both the script and the page follow: whole local days with the last one included, text matched by casefold (the page gets a table of the characters where JavaScript's `toLowerCase` differs from it), and no message without text returned by a filter. The tests run the written page in Node and check its results against `conscience/messages.py`.

The page reads a chunk only when a conversation or a search needs it, by adding a `<script>` for it: a page opened from disk can't fetch, and its policy forbids it anyway. It draws at most 100 messages at a time, with pages to move through the rest. A citation's "Read it in its conversation" opens the cited message among those around it, and a person on the graph opens their conversations. Message text goes in through `textContent` with `white-space: pre-wrap`, so line breaks and every character show as written and nothing becomes markup.

## Not built yet

- **M9's wifi-off recording.** The offline run is already proven from inside the process by the tests (a hook on every Python network call) and from the operating system's side by `scripts/netlog.py`, both run by hand.
