# conscience

A tool that builds a graph of the people and places in your messages, tracks how each relationship changed over time, and uses a local LLM to write short summaries, where every sentence points back to the messages behind it. Nothing leaves your machine.

## Requirements

- **A Mac with Apple Silicon (M1 or later), on macOS 14 Sonoma or later.** Intel Macs are not supported: ONNX Runtime, which runs the embedding model, publishes no Intel macOS build, so `uv sync` fails there.
- **[uv](https://docs.astral.sh/uv/).** It installs Python 3.13 itself if you don't have it. The `sqlite3` command-line tool is also needed, and macOS ships it.
- **Disk:** about 400 MB for the Python environment and the embedding model, plus your data folder (72 MB for about 19,000 messages on the Mac it was built on).
- **Memory:** every step except narration is light; the demo peaks at about 270 MB.
- **For narration** (`narrate` and `ground`, optional): [Ollama](https://ollama.com) and the Qwen3.5 9B model, a 7.6 GB download. Plan on 16 GB of RAM. It was built and measured on a 16 GB Mac, where 25 relationships took about 3.5 minutes; 8 GB has not been tried and is likely too little. Without the model, every other step still runs.
- **Full Disk Access** for the app you run it from, so it can copy your messages (Setup, step 2). The demo doesn't need it.

It has only been run on one person's real message history so far, so expect rough edges on yours.

## Try it without your data

```sh
uv sync
uv run python scripts/fetch_model.py   # once: the small embedding model
uv run python scripts/demo.py
```
This builds three years of made-up texts with six people who don't exist, then runs every step on them in a folder of their own (`~/Library/Application Support/conscience-demo`, never your real data folder). Each relationship is written to have a known shape, and both of the real chat.db's encoding quirks are in there. With the local model running (step 9 below), it narrates and checks those relationships too; without it, those two steps are skipped. Everything it prints is about made-up people, so it's safe to show. The test suite runs the same pipeline on it (`tests/test_demo.py`).

## Setup

See [Requirements](#requirements) first.

1. Install and check your machine:
   ```sh
   uv sync
   uv run python -m conscience doctor
   ```
   `doctor` names the app that needs Full Disk Access, tells you what is still missing, and exits non-zero until the pipeline can run.

   After this first install, set `export UV_OFFLINE=1` in the terminal you use for conscience (or add `--offline` after `uv run`). Without it, `uv run` re-checks one download, the spaCy language model, with GitHub before running anything, whenever uv considers its cached copy stale. conscience itself makes no connections; this is uv checking its install. The commands below are written without the flag.
2. **Grant Full Disk Access** to the app `doctor` names (System Settings → Privacy & Security → Full Disk Access, or `uv run python -m conscience doctor --open-settings`), then **quit and reopen that app** — the grant does not apply to already-running processes. macOS blocks `~/Library/Messages` and the Contacts databases without it.
3. Snapshot your data:
   ```sh
   ./scripts/snapshot.sh
   ```
   This copies `chat.db` and your Contacts databases into `~/Library/Application Support/conscience/snapshots/` as read-only, self-contained files, with a `manifest.json` recording row counts and source timestamps. The pipeline only ever reads these copies. Re-run it whenever you want fresh data — `doctor` tells you when the live data has moved on.
4. Build the message table (M1):
   ```sh
   uv run python -m conscience ingest
   ```
   Reads the snapshot into `memory.db`: text recovered (including from `attributedBody`), timestamps converted, every message tagged direct or group. Prints counts only, never message text.

   Message sources sit behind one interface (`conscience/sources/base.py`), and identity is `(source, source_id)`. iMessage on macOS is the only reader today; an iPhone backup, WhatsApp export or Signal database would be another file in `conscience/sources/`, with nothing downstream changing.
5. Work out who is who (M2):
   ```sh
   uv run python -m conscience resolve
   ```
   Runs all of M2: normalizes handles, reads Contacts, builds people, and proposes merges for handles Contacts cannot link. Counts only, no names.

   Then review what it could not decide — these show your handles and contact names, so run them yourself:
   ```sh
   uv run python -m conscience suggestions   # merge candidates, with the evidence for each
   uv run python -m conscience people        # who you talk to, most messages first
   ```
   Confirm a merge (or name someone, or mark a handle as a service) in `~/Library/Application Support/conscience/overrides.toml`, then re-run `resolve`. Nothing is ever merged on a guess.

   Check the result at any time:
   ```sh
   uv run python -m conscience verify
   ```
   Invariants (every handle maps to one person, every message attributed, you are one person) fail the run; judgement calls are listed as reviews. Counts only, no names.

   `conscience doctor` additionally fails if `memory.db` was built from an older snapshot than the one on disk — otherwise every later number would quietly describe stale data.
   It also checks the Contacts snapshots and `overrides.toml` against the exact input hashes recorded by the last successful `resolve`. Changes to either require `resolve` again, even when no messages changed. Older databases without these fingerprints need one `resolve` run to establish them.
6. Build the graph (M3):
   ```sh
   uv run python -m conscience graph
   ```
   People, the places they name, and edges between them — every edge carrying the message IDs behind it. Direct conversations and shared group chats are different edge types, never added together. Where the source lost your side of a conversation, the graph records a gap rather than an absent edge, so silence in the data never reads as silence between people. Counts only.

   Places come from a local spaCy model and are filtered hard: of 175 raw candidates here, 7 survive. Judging whether they are real means reading them, so run this yourself:
   ```sh
   uv run python -m conscience places              # what was kept
   uv run python -m conscience places --rejected   # and what was thrown away, with the reason
   ```
   `resolve` and `ingest` clear the graph, because it is built from what they produce — re-run `graph` after either. `verify` checks the graph's invariants alongside M2's.

   `event` nodes are deliberately not built: 60% of the dates in these messages are words like "tomorrow" with no calendar anchor, and a date is not an event. The measurement is in `docs/milestone.md`.
7. Read how each relationship changed (M4):
   ```sh
   uv run python -m conscience shape
   ```
   Weekly activity per relationship across the whole history — empty weeks included, because the silences are the signal — segmented into regimes and read as one of five shapes: steady, faded, new, reawakened, seasonal. Every change is dated and bracketed by the last message before it and the first after. Counts only.

   Whether a shape is right is something only you can judge, so these show names and are for your own terminal:
   ```sh
   uv run python -m conscience shape --list            # every relationship, numbered, with a sparkline
   uv run python -m conscience shape --person NAME     # one person: each change dated, with what was said either side
   ```
   The detector was tuned on synthetic series matched to your data's statistics rather than on your relationships themselves: 86% balanced accuracy on 500 held-out series, and it has never called a relationship seasonal that was not.
8. Find the moments worth narrating (M5):
   ```sh
   uv run python scripts/fetch_model.py      # once: the only step that downloads
   uv run python -m conscience retrieve
   ```
   The fetch installs a small local embedding model (all-MiniLM-L6-v2, 90 MB) at a pinned revision, checked against pinned hashes. It downloads two public files and sends nothing about you. `retrieve` then cuts every conversation into windows of a few messages and embeds each one on your CPU: about 4,300 windows in 6 seconds here. Embeddings are cached by what a window says, so a re-run, even after `ingest` and `resolve`, only embeds windows that new messages landed in.

   Then, for every relationship with a shape, it picks 8 windows worth narrating: the first exchanges on record, the busiest stretch, either side of each change `shape` found, the most recent, and places that came up. Each window is labelled with the moment it stands for, and every label is checked. Within each moment it prefers windows that say something over a lone "lol", and passes over near-copies of what it already picked. Counts only.

   Whether those are the right windows is yours to judge, so this one shows messages and is for your own terminal:
   ```sh
   uv run python -m conscience retrieve --person NAME   # every window picked for them, oldest first, and why
   ```
9. Narrate each relationship, with citations (M6):
   ```sh
   brew install ollama                          # once
   OLLAMA_NO_CLOUD=1 ollama serve               # in its own terminal; leave it running
   ollama pull qwen3.5:9b                       # once: the model download
   uv run python -m conscience narrate
   ```
   Run the server this way rather than with the Ollama app or `brew services`. With Ollama's defaults, its server contacts ollama.com for its cloud features, and the app checks for updates every hour (it updated itself once during this project). The network log below caught both. With `OLLAMA_NO_CLOUD=1` and no app, it reaches nothing.
   A local model (Qwen3.5 9B, served by Ollama on 127.0.0.1 only, with its step-by-step "thinking" turned off) writes a few sentences about each relationship from the windows `retrieve` picked. Every sentence must end with the numbers of the messages behind it. One that doesn't, or that cites a message it was never shown, is rejected and counted, never repaired, and the database refuses it as well. The model is pinned to one build; `doctor` says whether it is installed. Counts only.

   To read what it wrote about someone, each sentence over the messages it cites, and the lines it was not allowed to keep, run this in your own terminal:
   ```sh
   uv run python -m conscience narrate --person NAME
   ```
   Then check each sentence against the messages it cites (M7, counts only):
   ```sh
   uv run python -m conscience ground
   ```
   Every sentence gets a similarity to its sources and a verdict: clearly unsupported, clearly supported, or in between — which a second, yes/no question to the same local model decides ("do these messages show this is true?"). Its answers are cached, so a re-run asks nothing; without the model, the middle is reported as undecided rather than guessed (`ground --require-model` fails instead).

   No rate means anything until the verifier is checked against you. Label at least 50 sentences yourself (this shows message text, so run it in your own terminal):
   ```sh
   uv run python -m conscience ground --label
   ```
   For each sentence it shows the messages it cites and asks one question: *do these messages show it?* Answer from the messages alone, not from what you remember. You never see what the verifier decided, every answer is saved as you give it, and your labels survive every rebuild. A label holds for the messages it was given on: if a sentence is narrated again from messages that now read differently (an edit, a renamed contact), `--label` asks it again, and until it is narrated again its label waits. To go back over them — keep, change or delete each, again blind to the verifier:
   ```sh
   uv run python -m conscience ground --labelled            # every label
   uv run python -m conscience ground --labelled --only n   # just the ones you said are not shown
   ```

   With 50 or more labels, `ground` fits its thresholds to half of them and measures its agreement with you on the other half, which it never saw — then reports the **ungrounded rate**: the share of sentences not shown by the messages they cite. Your own labels give that rate directly for the sentences you labelled; the verifier's job is to match you on the rest. Because made-up sentences are rare, plain agreement flatters a verifier that waves everything through, so it is fitted for balanced accuracy and the report shows how many of your "not shown" sentences it caught and what doing nothing would score. To read what it caught, and where it disagrees with you (shows text):
   ```sh
   uv run python -m conscience ground --examples
   ```
   Until your own labels calibrate the thresholds, the report marks every rate as provisional.

   See it all on one page (M8):
   ```sh
   uv run python -m conscience visual --open
   ```
   A graph of the people and places, and a timeline below it. Drag the timeline, or press play, and each person, place and line fades by how active it was in the 8 weeks up to that date. A relationship that went quiet dims and comes back. Click a person for their shape, their weekly messages and what the narrator wrote, with every citation opening the message it cites. The page is four files in your data folder, opened from disk: no server, no downloaded library, nothing fetched, so it works with wifi off. It shows message text, so the command only prints counts and the path; `--open` opens it in your browser.
10. Verify timestamps against the Messages app:
   ```sh
   uv run python -m conscience spot-check
   ```
   Prints 10 messages spread across years, **including their text** — run it in your own terminal. Pass `--seed` to see the same 10 again.
11. Read one person's messages, filtered:
   ```sh
   uv run python scripts/messages.py --person NAME --from 2025-03-01 --to 2025-03-31 --grep dinner
   ```
   A template: fill in the block at the top of [`scripts/messages.py`](scripts/messages.py) or pass options (`--chat direct|group`, `--who them|me`, `--limit N --newest`). Read-only, and **shows message text** — run it in your own terminal.
12. Read unread messages without opening them:
   ```sh
   ./scripts/unread.sh                 # takes a fresh snapshot first
   ./scripts/unread.sh --no-snapshot   # from the last snapshot
   ```
   Every unread message this Mac has received, oldest first, senders named where `memory.db` knows them. It reads the snapshot copy only, so nothing is marked read and no read receipt is sent. **Shows message text** — run it in your own terminal.
13. Read everything the models were asked and answered:
   ```sh
   uv run python scripts/review_run.py                  # writes review.md in your data folder
   uv run python scripts/review_run.py --show-verdicts  # include the judge's answers before labelling is done
   ```
   One file with every prompt the narrator was sent, the sentences it kept and the lines it was refused, and every yes/no question put to the judge. It holds message text, so it goes to your private data folder (owner-only, never cloud-synced) and only the path is printed. The judge's answers stay out of it until every sentence is labelled, so they cannot sway your labels.
14. Run the tests:
   ```sh
   uv run pytest -m quick    # 106 tests, about 7 seconds: every stage and every privacy guarantee
   uv run pytest             # the full suite, about 80 seconds
   ```
   The quick set needs neither model. Running fewer tests changes nothing about how conscience runs; the full set is what catches a regression.

Progress, measurements and the reasoning behind each decision are in [`docs/milestone.md`](docs/milestone.md). How the stages fit together is in [`architecture.md`](docs/architecture.md), and where each file lives is in [`structure.md`](docs/structure.md). M0–M5 are done, every owner check included: all 20 of the owner's top 20 relationship shapes match what they remember, and the windows picked for 3 relationships are ones they'd have picked themselves (re-confirmed 2026-11-06 on refreshed data). M6 (cited narration) is done: on 2026-11-28 the local model narrated all 25 relationships, 130 sentences kept, each citing only messages it was shown. M7 (groundedness) has its number: see [Results](#results-does-the-narrator-make-things-up-m7) below.

Personal data lives in `~/Library/Application Support/conscience/` (override with `CONSCIENCE_DATA_DIR`), outside the repo and outside any cloud-synced folder. `data/` stays gitignored as a backstop.

## Results: does the narrator make things up? (M7)

Measured 2026-11-29 on the owner's own message history.

**Method.** The local model narrated all 25 relationships. It wrote 151 lines. 18 of them (12%) were refused before any check, because they cited nothing or cited a message the model was never shown. That left 130 sentences. The owner labelled 129 of them by hand with one question: *do the messages this sentence cites show that it is true?* The labelling screen shows the sentence and its cited messages exactly as the model saw them, dates included, and nothing the automatic checker thought.

**Result: 0 of 129 sentences are not shown by the messages they cite (95% interval 0–3%).** The first pass of labelling marked 7 as "not shown". On re-reading, the owner judged every one a fair summary of its messages. The citation rule throws away the worst lines before any check, and of what got through, the owner found nothing unsupported.

**A made-up sentence, on made-up data.** The demo history shows what a failure looks like, with nothing private in it. Narrating "Maya Chen" in one run (2026-11-29), the model was shown 23 messages: her signing up for a climbing gym, a long weekend in Montreal, a new job, holiday plans. It wrote only this:

> You and Maya Chen planned a hiking trip for the long weekend. [3, 5]
> Maya Chen asked you to bring the tent. [6]

The messages it cites are "intro class is thursday at 7, come with me", "I will absolutely laugh" and "I finally sent the V3 on the overhang". No message mentions hiking or a tent. Both sentences cite messages the model really was shown, so the citation rule couldn't stop them, and the checker flagged both. The model's wording varies from run to run; later runs wrote more about Maya, and still sent her on a hiking trip.

**The automatic checker does not work on the owner's sentences, and the report says so.** It has two tiers. Embedding similarity between a sentence and its sources can reject a sentence that is about something else. Every other sentence goes to a yes/no question asked of the same local model. The similarity cut was fitted on half the owner's labels and scored on the other half (re-run 2026-11-30, after similarity stopped being able to accept a sentence on its own):

| | |
|---|---|
| Agreement with the owner, held-out half | 69% (95% interval 57–79%) |
| Calling every sentence supported would score | 100% |
| Sentences wrongly flagged, held-out half | 20 of 64 |
| Made-up sentences caught | untested: there were none |

With every label "shown", any similarity cut could only reject sentences the owner accepted, so the fit switched similarity off and the judge decides every sentence. Under the old rule, the same labels scored 97% with 2 of 64 flagged. That was not a better checker: high similarity was calling sentences supported before the judge could object, the same rule that let 30 of 36 planted falsehoods through (below).

The yes/no judge on its own rejects 36 of the 129 sentences the owner accepts (28%). The rejections follow how far a sentence goes beyond its sources. Among sentences with a quarter to half of their words absent from the messages they cite, it rejects 13%; among those with over three quarters absent, 52%. Rejected sentences cite one message where accepted ones cite two. Direct and group chats are rejected alike, as are sentences with and without dates. So the judge reads a fair summary as unsupported where the owner reads it as shown, the same strictness that made it reject 3 of the 14 planted true sentences (each adds a small inference, such as "your talk" for "the talk"). Rewording it to accept a fair summary didn't help (38 of 129). Letting it reason before answering didn't either: on a sample of 35 it rejected 12, and 5 of its answers weren't a plain yes or no. So `conscience ground` reports the owner's labels as the result and gives the checker's flags as a count, not a rate.

**On sentences with known answers, the judge works.** With no made-up sentences among the owner's labels, there was nothing to catch. So `scripts/planted.py` plants them on the demo history: 14 true sentences and 39 false ones, each wrong in one way (an added detail, the wrong person, the wrong time, the opposite, or a swapped fact). Each is checked exactly as `ground` checks a narrated sentence:

| How it decides | False sentences caught | True sentences rejected |
|---|---|---|
| Similarity alone | 0 of 39 | 0 of 14 |
| The yes/no judge alone | 36 of 39 (92%) | 3 of 14 |
| Both tiers, as first built | 6 of 39 (15%) | 0 of 14 |
| Both tiers, as `ground` decides now | 36 of 39 (92%) | 3 of 14 |

Similarity measures whether a sentence is about the same thing as its sources, not whether it's true, and every planted falsehood is on topic. As first built, high similarity marked a sentence supported before the judge's answer counted, which threw away most of what the judge caught. Now similarity can only reject a sentence, and the judge decides every sentence that similarity doesn't reject. Planted falsehoods are cleaner than the model's own mistakes, and on the owner's real sentences the judge rejects more true ones (28%). So this shows the judge can catch made-up sentences, not how often it would catch the narrator's.

**Limits.** This is one person's history, labelled by one person, who also built the tool. With no made-up sentences among 129, the owner's labels can't show whether a checker would catch one; the planted sentences can, but only for simpler mistakes than the model's own. The numbers will move if the labels are revised. The full record, including the judge trials, is in [`docs/milestone.md`](docs/milestone.md).

## The engineering problems

Most of the work is in reading Apple's message database correctly. Two problems took the most work, and a third wasn't expected.

**1. Text hidden in a binary blob.** On newer macOS, a message's `text` column is often empty and the words live in `attributedBody`, a serialized `NSAttributedString`. Most advice says it's an NSKeyedArchiver plist. On this Mac it never is: every blob is the older NSArchiver "typedstream" format (it starts `\x04\x0bstreamtyped`), and plist decoders read nothing from it. [`sources/attributed_body.py`](conscience/sources/attributed_body.py) unarchives it with `pytypedstream` and takes the first `NSString` it finds, which is the message. For blobs the library rejects, a fallback reads the bytes directly. After the `NSString` class name comes a `+` marker, then a length (one byte, or `0x81` and two bytes, or `0x82` and four), then the UTF-8 text.

Checking a decoder normally means reading messages. Here it didn't. 21,659 rows carry both a `text` value and a blob, so each blob was decoded and compared with its own `text`, and only the agreement was printed. Both decoders matched 100%. On the real data, 245 messages had text only in the blob, and overall coverage of messages that should have text is 99.78%.

**2. Two clocks in one column.** `message.date` counts from 1 January 2001, not 1970, and in two units: seconds on older macOS, nanoseconds on newer. Both can sit in the same database. Dividing everything by 10⁹ puts every seconds-encoded message within a second of midnight on New Year's 2001, and not dividing puts nanosecond dates billions of years in the future. The unit is read from the size of the number ([`sources/imessage.py`](conscience/sources/imessage.py)). Any nanosecond value later than 00:01:40 on 1 January 2001 is above 10¹¹, and any seconds value before the year 5000 is below it. Then 978,307,200 seconds are added to reach Unix time. This Mac's history happens to be all nanoseconds, so the seconds branch is proven on tests and on the demo history, whose messages before 2024 are stored in seconds. It hasn't been tested on real old data.

**3. Messages that lose their chat.** 1,263 messages (5.7%) had no row linking them to a conversation, and weren't in any deletion table either. Dropping them would have cut a false silence into a year and a half of the history. Group messages always carry a room name and direct ones never do (checked on 17,152 linked rows). So a message without one was direct: 785 were re-linked to the sender's only direct chat and marked as inferred, and the rest were kept or logged rather than guessed.

## Privacy guarantees

- **Checked by the operating system, not just by the code.** [`scripts/netlog.py`](scripts/netlog.py) runs a command (by default the whole demo, model included) while macOS's own `nettop` logs every connection on the machine, and `lsof` samples the sockets each of the run's processes holds. It keeps only the run's rows and the local model server's, and fails if either shows a connection to another machine. It also has to show it can see: a capture that didn't work (`nettop` failed to start, stopped by itself, wrote nothing it could read, or took no readable sample listing a process after the command ended) is INCONCLUSIVE, never a pass; it counts the connections to the local model it caught, and `--control` makes one deliberate attempt at an unroutable documentation address that it must flag. On the demo with the model: 26 model connections caught, nothing outside, control caught. `nettop`'s raw output covers every app, so it's owner-only from its first byte and deleted however the run ends, Ctrl-C and SIGTERM included; cancelling a run also stops the command and everything it started, even what it left running after it exited, and two runs can't share an output folder. Run it yourself with `uv run python scripts/netlog.py --control`; nothing runs it automatically.
- **What it found.** ONNX Runtime, the library that runs the embedding model, bundles Microsoft's telemetry client in its macOS build. Every run that embedded text (`retrieve`, `ground`) posted usage events to `mobile.events.data.microsoft.com`, about 10 KB each way. Microsoft documents these events as describing the model session, not its inputs, but the traffic is encrypted, so that couldn't be checked here. It went through Apple's networking framework, so the Python guard below never saw it, and `lsof` couldn't either. conscience now switches that telemetry off before the library starts (2026-11-30), and the check above confirmed it stays off with the embedder held open for 30 seconds. This was found by the check above, not by reading the code.
- **And what it found in the model server.** With its defaults, Ollama's server opened HTTPS connections to ollama.com while the demo ran, and the Ollama app checks for updates hourly. Neither is conscience, and neither touches your messages: the server only answers conscience's requests on 127.0.0.1. But "nothing leaves the machine" has to cover what you run alongside it. With `OLLAMA_NO_CLOUD=1` and no app, the same run shows nothing outside (step 9 says how to start it).
- **The wifi-off run** is one command: [`scripts/offline_demo.sh`](scripts/offline_demo.sh) shows the Mac is offline (and stops if it isn't), starts a cloud-off model server, runs every step on the demo under the network log, and opens the page. It needs the pinned model, not just a server that answers: without it the run fails rather than skipping the model's two steps or checking by similarity alone, and opens no page.
- `conscience.netguard.install()` makes any Python connection, datagram, or DNS lookup to a non-loopback address raise. Loopback stays open for the local model server. Every test runs under it. It covers Python's own sockets only, which is why the check above exists.
- `tests/test_dependencies.py` fails if a cloud or telemetry SDK enters `uv.lock` as a package. It couldn't catch one compiled inside another library's binary, as ONNX Runtime's was.
- The spaCy model is a pinned dependency in `uv.lock`, installed with everything else, and loading it under the network guard is tested. `uv run` re-checks its download URL with GitHub unless run offline (see Setup step 1).
- Snapshots are opened with SQLite's read-only mode, and the files themselves are write-protected.
- The snapshot script and `memory.db` refuse to write into cloud-synced folders — iCloud Drive (including Desktop & Documents sync), Dropbox, Google Drive, OneDrive — so message history can't be uploaded by a sync client. Symlinks are resolved before checking.
