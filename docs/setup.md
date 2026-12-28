# Setup on your own messages

Check [the requirements](../README.md#requirements) first. Every command that prints names or message text says so; run those in your own terminal. Everything else prints counts only.

Personal data lives in `~/Library/Application Support/conscience/` (override with `CONSCIENCE_DATA_DIR`), outside the repo and outside any cloud-synced folder. `data/` stays gitignored as a backstop.

`uv run python -m conscience start` does steps 2 to 9 in one command, and picks up where it stopped: it opens the Full Disk Access pane and stops if access is missing (with no Contacts database on the Mac it goes on, and warns that names may be missing), takes a copy if there is none (`--refresh` for a new one), skips each step whose output is current (one that failed or was interrupted runs again), runs `narrate` and `ground` only if the local model is ready and private, and opens the page. If the model fails partway, it says so and still opens the page; run `start` again to finish the summaries. This page is each step on its own, and what to check after it; [troubleshooting.md](troubleshooting.md) lists what can go wrong and what to do.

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

   If someone is saved in more than one Contacts account (iCloud and Google, say), their cards share a number but not an ID, so `resolve` leaves that number unnamed. When the cards carry the same name, `suggestions` lists them with the `[[merge]]` and `[name]` entries to add, because two people with one name can also share a family number.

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

   To put places on the map, fetch the list of the world's cities, regions and countries, once:
   ```sh
   uv run python scripts/fetch_places.py           # 3.9 MB, checked against a pinned hash
   uv run python -m conscience places --locate     # if you had already run `graph`
   ```
   The lookup happens on your Mac: the names in your messages are never sent anywhere. Without the list everything else still works, and places have no position.

   A name that could be more than one place, such as London, goes on the map only if where you live and what your messages say clearly favour one. Otherwise it is left off until you say which:
   ```sh
   uv run python -m conscience places --ambiguous       # asks about each one (shows message text)
   uv run python -m conscience places --change london   # decide one again
   ```
   `places` shows where each one is, and marks those it settled itself as "(worked out)": check them, since a guess can be wrong. Your answers are kept in `places.toml` in the data folder and survive every rebuild. Answering changes only positions, never the summaries.

   Places come from a local spaCy model and are filtered hard: of 175 raw candidates here, 7 survive. Judging whether they are real means reading them, so run this yourself:
   ```sh
   uv run python -m conscience places              # what was kept
   uv run python -m conscience places --rejected   # and what was thrown away, with the reason
   ```
   `resolve` and `ingest` clear the graph, because it is built from what they produce — re-run `graph` after either. `verify` checks the graph's invariants alongside M2's.

   `event` nodes are deliberately not built: 60% of the dates in these messages are words like "tomorrow" with no calendar anchor, and a date is not an event. The measurement is in [milestone.md](milestone.md).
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
   uv run python scripts/fetch_model.py      # once: a download
   uv run python -m conscience retrieve
   ```
   The fetch installs a small local embedding model (all-MiniLM-L6-v2, 90 MB) at a pinned revision, checked against pinned hashes. It downloads two public files and sends nothing about you. `retrieve` then cuts every conversation into windows of a few messages and embeds each one on your CPU, a few thousand windows in seconds. Embeddings are cached by what a window says, so a re-run, even after `ingest` and `resolve`, only embeds windows that new messages landed in.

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
   Run the server this way rather than with the Ollama app or `brew services`. With Ollama's defaults, its server contacts ollama.com for its cloud features, and the app checks for updates every hour (it updated itself once during this project). The network log caught both ([privacy.md](privacy.md)). With `OLLAMA_NO_CLOUD=1` and no app, it reaches nothing.

   This is checked, not only advised. Before each request to the model, `narrate` and `ground` look up the process listening on its port. They go on only if it is your own `ollama serve`, started with `OLLAMA_NO_CLOUD=1`; otherwise they stop and say why, without sending it. `doctor` runs the same check and fails on it. Three things trip it:
   - **An `ollama` command with no server running.** `ollama pull` or `ollama list` can start the Ollama app, which then takes the port. Start `OLLAMA_NO_CLOUD=1 ollama serve` first, and keep its window open.
   - **The app at login.** Turn it off in System Settings › General › Login Items.
   - **An app that won't quit.** If Quit Ollama in the menu bar, or `osascript -e 'quit app "Ollama"'`, is refused, run `pkill -x Ollama`.

   A local model (Qwen3.5 9B, served by Ollama on 127.0.0.1 only, with its step-by-step "thinking" turned off) writes a few sentences about each relationship from the windows `retrieve` picked. Every sentence must end with the numbers of the messages behind it. One that doesn't, or that cites a message it was never shown, is rejected and counted, never repaired, and the database refuses it as well. The model is pinned to one build; `doctor` says whether it is installed. Counts only.

   To read what it wrote about someone, each sentence over the messages it cites, and the lines it was not allowed to keep, run this in your own terminal:
   ```sh
   uv run python -m conscience narrate --person NAME
   ```
   Then check each sentence against the messages it cites (M7, counts only):
   ```sh
   uv run python -m conscience ground
   ```
   Every sentence gets a verdict in two tiers. First, its similarity to the messages it cites: below a cut, it is unsupported. Similarity can only reject a sentence, never show that it is true, because a false sentence can be about the same thing as its sources. Every other sentence is decided by a yes/no question to the same local model ("do these messages show this is true?"). Its answers are cached, so a re-run asks nothing; without the model, or if its answer is not a plain yes or no, those sentences are reported as undecided rather than guessed (`ground --require-model` fails instead).

   No rate means anything until the verifier is checked against you. Label at least 50 sentences yourself (this shows message text, so run it in your own terminal):
   ```sh
   uv run python -m conscience ground --label
   ```
   For each sentence it shows the messages it cites and asks one question: *do these messages show it?* Answer from the messages alone, not from what you remember. You never see what the verifier decided, every answer is saved as you give it, and your labels survive every rebuild. A label holds for the messages it was given on: if a sentence is narrated again from messages that now read differently (an edit, a renamed contact), `--label` asks it again, and until it is narrated again its label waits. To go back over them — keep, change or delete each, again blind to the verifier:
   ```sh
   uv run python -m conscience ground --labelled            # every label
   uv run python -m conscience ground --labelled --only n   # just the ones you said are not shown
   ```

   With 50 or more labels, `ground` fits the similarity cut to half of them (which can switch similarity off, leaving every sentence to the model) and measures its agreement with you on the other half, which it never saw — then reports the **ungrounded rate**: the share of sentences not shown by the messages they cite. Your own labels give that rate directly for the sentences you labelled; the verifier's job is to match you on the rest. Because made-up sentences are rare, plain agreement flatters a verifier that waves everything through, so it is fitted for balanced accuracy and the report shows how many of your "not shown" sentences it caught and what doing nothing would score. To read what it caught, and where it disagrees with you (shows text):
   ```sh
   uv run python -m conscience ground --examples
   ```
   Until your own labels calibrate the cut, the report marks it as provisional and gives no verifier rate.

   See it all on one page (M8):
   ```sh
   uv run python -m conscience visual --open
   ```
   It opens on a globe, with a light on each place that has a position. At the bottom is a list of every place named in your messages. Choose one to turn the globe to it and see who named it; one that isn't on the globe says why, and what to run if that would settle it. A place is somewhere that was *mentioned*, not proof that anyone lives there.

   Press **Open memory graph** for a graph of the people and places, and a timeline below it. Click the name **conscience** at the top left to fly back the same way; it finishes on the place you chose, if you chose one. Click or press Escape to skip either flight; if your Mac is set to reduce motion, there is none. The globe icon above the play button shows the globe beside the graph, and hides it again; in a narrow window it closes when you choose someone, to show their details. Drag the timeline, or press play, and each person, place and line fades by how active it was in the 8 weeks up to that date. A relationship that went quiet dims and comes back. Click a person for their shape, their weekly messages and what the narrator wrote, with every citation opening the message it cites. Drag the edge of that panel to change its width. The page is a few files in your data folder, opened from disk: no server, no downloaded library, nothing fetched, so it works with wifi off. It shows message text, so the command only prints counts and the path; `--open` opens it in your browser.

   To search and read every message on the same page, add `--messages`:
   ```sh
   uv run python -m conscience visual --messages --open
   ```
   The page's **Messages** tab then lists every conversation, one-on-one and group. Find a person by name, number or email, search for a word, pick a date range, or show only their side or yours. Click a citation's "Read it in its conversation", or "Read your messages" on a person, to jump there from the graph. It works without the local model. This writes your **whole message history** into the page's folder (owner-only, as the rest of it), so it's off unless you ask. `start` and `report --rebuild` keep the messages if they are there. Running `conscience visual` again without `--messages` takes them back out.
10. Verify timestamps against the Messages app:
   ```sh
   uv run python -m conscience spot-check
   ```
   Prints 10 messages spread across years, **including their text** — run it in your own terminal. Pass `--seed` to see the same 10 again.
11. Read one person's messages, filtered:
   ```sh
   uv run python scripts/messages.py --person NAME --from 2025-03-01 --to 2025-03-31 --grep dinner
   ```
   A template: fill in the block at the top of [`scripts/messages.py`](../scripts/messages.py) or pass options (`--chat direct|group`, `--who them|me`, `--limit N --newest`). Read-only, and **shows message text** — run it in your own terminal. The page's Messages tab (`conscience visual --messages`) follows the same rules, so a person's messages there are the ones this prints.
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

To run the tests, see [testing.md](testing.md).
