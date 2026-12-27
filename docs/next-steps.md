# Next steps: from a working prototype to something others can use

Written 2026-12-23. This lists what is wrong or missing today, and how to fix each part, in the order to do them. [milestone.md](milestone.md) records what has been done; this file is what comes next. Each section gives the problem, the fix, and how to tell it is done.

| # | Section | Size | Depends on | Status |
|---|---|---|---|---|
| 1 | [Back up, take a fresh copy, rebuild](#1-back-up-take-a-fresh-copy-rebuild-run-every-step) | small | nothing | **done 2026-12-25** |
| 2 | [`doctor` and Ollama's port](#2-doctor-and-ollamas-port) | small | nothing | **done** (#33) |
| 3 | [What the checker needs](#3-what-the-checker-needs) | large | 1 |  |
| 4 | [`conscience start`](#4-conscience-start-usable-by-someone-who-isnt-the-owner) | medium | 2 | **built** (#34); not yet run on a Mac new to it |
| 5 | [Clear messages for common failures](#5-clear-messages-for-common-failures) | medium | 4 (alongside) | **built** (#35), all but partial history |
| 6 | [Testers](#6-testers) | medium | 4, 5 | the report and guide are **built** (#37); no testers yet |
| 7 | [Offline place lookup](#7-offline-place-lookup) | medium | nothing | **built** (#38) |
| 8 | [Ambiguous place names](#8-ambiguous-place-names) | medium | 7 | **built** (#42) |
| 9 | [The globe in `conscience visual`](#9-the-globe-in-conscience-visual) | large | 7, 8 | **built** (#43); not yet looked at on the owner's data |

Sections 1 and 2 can be done in a day. Sections 4–6 make it usable by others; sections 7–9 make the new design work on real data. The two tracks touch different code and can run side by side. Section 3 is the open research problem; it needs neither track, and neither needs it.

---

## 1. Back up, take a fresh copy, rebuild, run every step

**Done 2026-12-25.** `doctor` shows no `FAIL` lines and `verify` passes. Compared with the backup: 19,320 messages (was 18,912), 289 persons (276), 250 in the graph (238), 7 places (7), shapes 18 faded, 5 new, 2 steady (17, 6, 2), 25 narrations with 139 sentences (130). The new numbers are in [results.md](results.md). Two lessons:

- **The old labels did not carry over.** The rebuild reworded almost every sentence: 12 of the 129 labels matched a sentence again, and those 12 with their messages shown differently, so they were asked again. A rebuild means labelling again.
- **A label given too fast can't be told from one that was read.** The first pass gave 139 labels in 32 seconds. It was gone back over with `ground --labelled`, but that screen records nothing when a label is kept, so the data can't show it was read. See section 3, item 7.

The problems as they stood before:

### Problems

- **The owner's built data is three weeks old.** `memory.db` and the page in `visual/` were built on 2026-12-03. `doctor` fails two checks: `memory.db matches the snapshot` (it was built from snapshot `04e32b303822`; the one on disk is `1b4fbea17d72`) and `Resolution matches Contacts and overrides` (Contacts changed after `resolve` ran).
- **The snapshot taken on 2026-12-22 is already behind.** `doctor` warns `snapshot is 1d old; live data is newer`.
- **A rebuild deletes the summaries.** `ingest` hands out new message ids, and every layer above M2 is dropped with it ([conscience/derived.py](../conscience/derived.py)): the 25 narrations, their 828 cited-message rows, the 29 narration attempts and the last `ground` run. Nothing else stores them.
- **What survives:** the 129 hand labels (`gold_labels`, `gold_answers`, kept on purpose by [conscience/ground/gold.py](../conscience/ground/gold.py)) and the judge's cached answers (`judgements`). There is no `overrides.toml` yet, so there are no hand merges to lose.

### Solution

1. **Back up** the current build, so the 2026-12-03 summaries can still be read and compared:
   ```sh
   cd ~/Library/Application\ Support/conscience
   cp memory.db memory-2026-12-03.db
   cp -R visual visual-2026-12-03
   cd ~/projects/memory-graph
   ```
   The copies stay in the data folder, which is owner-only and not cloud-synced. Don't put them anywhere else.
2. **Start the local model** in its own terminal and leave it running: `OLLAMA_NO_CLOUD=1 ollama serve`. The Ollama app must not be running (section 2).
3. **Take a fresh copy and rebuild:**
   ```sh
   export UV_OFFLINE=1
   ./scripts/snapshot.sh
   uv run python -m conscience ingest
   uv run python -m conscience resolve
   uv run python -m conscience graph       # slow: place finding reads every message
   uv run python -m conscience shape
   uv run python -m conscience retrieve
   uv run python -m conscience narrate     # about 3.5 minutes for 25 relationships
   uv run python -m conscience ground
   uv run python -m conscience visual --open
   ```
4. **Check:** `uv run python -m conscience doctor` and `uv run python -m conscience verify`.
5. **Compare with the backup.** Counts only, for example people (276 persons, 238 in the graph), places (7), shapes (17 faded, 6 new, 2 steady). A large unexplained jump means something changed in the source, not only new messages.
6. **Relabel what is new.** `ground` reuses the labels for sentences that are word-for-word the same with the same sources. New sentences need labelling before the result in [results.md](results.md) can be updated.

**Rolling back:** stop, then copy `memory-2026-12-03.db` back to `memory.db` and `visual-2026-12-03` back to `visual`.

### Done when

- `doctor` shows no `FAIL` lines, and `verify` passes.
- The page opens with messages up to today and 25 or so new summaries.

---

## 2. `doctor` and Ollama's port

### Problems

- **`doctor` trusts whichever server answers on port 11434.** `check_local_model` in [conscience/doctor.py](../conscience/doctor.py) asks the server which models it has, and passes if the pinned model is there. On 2026-12-22 the server on that port was the Ollama desktop app's (`/Applications/Ollama.app/Contents/Resources/ollama serve`), running with `OLLAMA_NO_CLOUD=0`. `doctor` would have reported `ok`, and `narrate` would have sent message text to a server with its cloud features on. The privacy promise depends on a setup step that nothing checks.
- **The `ollama` command can start the app.** With no server running, `ollama list` appears to have launched the Ollama app, which then took the port. A user following the setup guide can break it by running a harmless-looking command.
- **The app is hard to stop.** `osascript -e 'quit app "Ollama"'` returned `User canceled (-128)` and left it running.
- **`doctor` is optional.** Even a correct check only helps if someone runs it. `narrate` and `ground` talk to the model without asking the same question.

### Solution

1. **Identify the process on the port.** In `check_local_model`, after the server answers:
   - Find the listening process: `lsof -nP -iTCP:11434 -sTCP:LISTEN -t`. That works with no new dependency. Use the host and port the model client is configured with, not a hard-coded 11434, if `OLLAMA_HOST` is supported.
   - Read its command: `ps -o command= -p <pid>`. A path inside `Ollama.app` means the app's server.
   - Read its environment: `ps -E -o command= -p <pid>`. macOS shows the environment of your own processes. Look for `OLLAMA_NO_CLOUD=1`.
2. **Decide the result:**
   - The app's server, or `OLLAMA_NO_CLOUD` missing or not `1`: **`FAIL`, not `warn`**. It's a privacy failure. The fix line: quit the Ollama app (menu bar › Quit Ollama, or `pkill -x Ollama`), then `OLLAMA_NO_CLOUD=1 ollama serve`.
   - A process owned by another user, or one whose environment can't be read: `warn`, saying it can't confirm the server is private.
   - Nothing listening: as today, an advisory `warn` with the setup line.
3. **Run the same check inside `narrate` and `ground`,** before the first request, and refuse to start on a `FAIL`. Put the check in one function, shared by `doctor` and the model client, so the two can't disagree.
4. **Tests:**
   - Feed the parser recorded `lsof` and `ps` output: the app, a plain `ollama serve` with and without the variable, another user's process, nothing listening.
   - One test that `narrate` refuses on a `FAIL` without sending anything.
5. **Docs.** In [setup.md](setup.md) step 9 and the README:
   - Don't run `ollama list` or `ollama pull` unless `ollama serve` is running in its own window, because they can start the app.
   - Turn off Ollama in System Settings › General › Login Items.
   - How to stop the app when `quit` is refused.
   - Add a line to [privacy.md](privacy.md): the server is now checked, not only documented.

### Done when

- With the Ollama app running, `doctor` fails, and `narrate` refuses to start.
- With `OLLAMA_NO_CLOUD=1 ollama serve`, both pass.

---

## 3. What the checker needs

### Problem

`conscience ground` checks each sentence in two tiers. Embedding similarity can only reject a sentence. A yes/no question to the local model, the "judge", decides everything else ([conscience/ground/judge.py](../conscience/ground/judge.py)). Measured in [results.md](results.md):

- **On real sentences it rejects too many.** The owner labelled 134 sentences (after the 2026-12-25 rebuild; 129 before), and all as shown by their cited messages. The judge (`judge-2`) rejects 37 of them (28%). On the held-out half, it agrees with the owner 70% of the time. Calling everything supported would score 100%.
- **On planted sentences it works.** It catches 36 of 39 made-up false sentences on the demo data, but rejects 3 of 14 true ones.
- **Its rejections follow how far a sentence goes beyond its sources.** It rejects 21% of sentences with a quarter to three quarters of their words absent from the cited messages, and 44% of those with over three quarters absent. Rejected sentences cite one message; accepted ones cite two.
- **It may be stricter on group chats.** After the rebuild it rejects 15% of direct-chat sentences and 36% of group-chat ones; in November they were alike. A lead only: 25 relationships.
- **Rewording didn't help.** A "fair summary" wording (`fair`) rejected 38 of 129. Letting it reason first (`think`) rejected 12 of 35, and 5 of its answers weren't a plain yes or no.
- **It is the same model that wrote the sentences,** so it may share their blind spots.
- **Catching can't be measured on real data.** No real sentence is labelled "not shown", so the owner's labels can measure false alarms but not whether the checker catches a real mistake.

So `ground` reports the owner's labels as the result and gives the checker's flags as a count, not a rate. That is honest, but it means the checker isn't yet doing its job.

### What it needs

Listed most useful first. Items 1 and 2 are the ones that need the owner.

1. **Real sentences known to be false.**
   - **Why:** this is the biggest gap. Without them, no change to the checker can be shown to keep catching mistakes while it stops rejecting fair ones.
   - **How:** generate altered copies of the owner's own accepted sentences, locally, the way `scripts/planted.py` does for the demo. Swap the person, shift the time, negate it, add a detail, swap a fact. Then label them by hand on the existing labelling screen. About 60 altered sentences, which gives a "not shown" set alongside the 134 "shown".
   - **Privacy:** nothing leaves the Mac. They are the owner's sentences, labelled by the owner.
   - **Needs from the owner:** an hour or two of labelling.
2. **A middle answer in the labels.**
   - **Why:** today a label is "shown" or "not shown". Many rejected sentences are probably fair inferences, such as "your talk" for "the talk". Calling those "shown" hides exactly where the judge and the owner disagree.
   - **How:** add "fair inference" as a third label. Record it in `gold_answers`, and keep the old two-way result comparable by counting it as "shown".
   - **Needs from the owner:** a decision on the scheme, and a relabel of the 37 sentences the judge rejects.
3. **Fix it at the source: better citations.**
   - **Why:** rejected sentences cite one message where accepted ones cite two. The narrator may be citing too little, so the judge is right that the *cited* message alone doesn't show the sentence.
   - **How:**
     - Test whether the support was in messages it saw but didn't cite: run the judge on the sentence against the whole window it was narrated from. If that passes where the cited messages fail, the problem is citing, not truth.
     - Then change the narration prompt to ask for every message a sentence relies on, as a new prompt version so results stay comparable. Or add a citation-repair step that adds the window's supporting messages. Re-measure the 28%.
4. **A second, different judge.**
   - **Why:** the judge is the same model as the narrator.
   - **How:** two candidates, both local.
     - A natural-language-inference model: a classifier trained to say whether one text entails another. A small cross-encoder in ONNX fits the existing ONNX Runtime setup.
     - A different small instruction model in Ollama.
   - Compare each on the 134 labels and the planted sets, alone and alongside `judge-2`. One rule to try: flag a sentence only when both judges reject it.
   - **Needs from the owner:** approval for one more model download, pinned by hash like the existing two.
5. **A target set in advance.** Agree on one before testing, for example: on the held-out labels, at most 10% of accepted sentences flagged, while catching at least 90% of planted false sentences and of item 1's altered ones. Without a target, any result can be read as progress.
6. **Labels from someone else, eventually.** All labels are the builder's own. A tester labelling their own summaries (section 6) is the only way to see whether the result generalises. Keep that local too: they would report the counts only.
7. **Labels that show they were read.**
   - **Why:** a label is the evidence, and one given in a quarter of a second is evidence of a key press. Section 1's first pass was 139 in 32 seconds, and `ground --labelled` records nothing when a label is kept.
   - **How:** record when each label is reviewed and kept, not only when it changes. Have `ground` report how long labels took, as a count of answers given in under, say, two seconds, so a rushed pass shows up in the report rather than only in the timestamps.
8. **Why group chats are rejected more.** Test whether it is the chat or the relationship: compare the judge's rate on each relationship, and check whether group sentences cite messages from more speakers. Only worth doing after item 3, which may explain it.

### Done when

- The checker meets the target on both real "not shown" and real "shown" sentences.
- `ground` can then report the checker's result as a rate again, and [results.md](results.md) is rewritten from the new numbers.

---

## 4. `conscience start`: usable by someone who isn't the owner

### Problems

- **Too many manual steps.** Getting from install to a page takes 13 commands: `uv sync`, the model fetch, `UV_OFFLINE=1`, `doctor`, `snapshot.sh`, then 8 pipeline steps. They must be run in order, and a stale step is silently wrong unless `doctor` is run.
- **Full Disk Access can't be requested.** macOS has no prompt for it and no app can grant it to itself. The user switches it on in System Settings, for the app they run conscience from: Terminal, iTerm, VS Code. Then they have to quit and reopen that app, because macOS doesn't apply the change to an app that's already running.
- **The model is a separate setup** with the pitfalls in section 2.

### Solution

Add a `start` subcommand to [conscience/__main__.py](../conscience/__main__.py) that takes a user from nothing to an open page, picks up where it stopped, and prints counts only.

1. **Pre-flight checks.**
   - Stop with a clear message on an Intel Mac, a macOS version before 14, too little disk space (about 400 MB plus roughly 4 KB a message), or `UV_OFFLINE` not set.
   - Say up front whether summaries will be possible: 16 GB of RAM and the model installed.
2. **Access.**
   - Run `check_messages_access` and `check_contacts_access`. If Messages is readable and the Mac has no Contacts database, warn that names may be missing and go on. If there is no Messages database, say so and stop: access wouldn't help. Otherwise, if either fails, name the app that needs access (`responsible_app()` already does this) and open the pane (`open 'x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles'`, as `doctor --open-settings` does).
   - Then say exactly: *switch on "<app>", choose Quit & Reopen when macOS asks, then run `conscience start` again.*
   - Exit there. Don't poll: access won't appear until the app restarts. (The first-run mock-up showed "checking every 2 seconds". That is wrong and should be changed to this.)
3. **Copy the messages.** Run `scripts/snapshot.sh` if there is no copy, or it's older than a set age. Show the message and contacts counts.
4. **Build.**
   - Run `ingest`, `resolve`, `graph`, `shape`, `retrieve` in order. Skip any step whose output is already current, using the same tests `doctor` uses (`check_memory_db_current`, `check_resolution_current` and the per-layer state). Running it twice in a row does nothing the second time.
   - Output being there doesn't mean the step passed: `ingest`, `graph` and `shape` check what they wrote after committing it. Each step is recorded as unfinished until it returns 0, and an unfinished step is never skipped.
   - `scripts/demo.py` already runs every step in order; share its step runner, not a second copy.
5. **People to confirm.** If `resolve` produced merge suggestions, say how many and point to `conscience suggestions`. Don't block on it.
6. **Summaries.**
   - If the model check passes (section 2's version), run `narrate` and `ground`.
   - If not, skip them, say why in one line and how to set it up, and continue. The page works without them.
   - If either fails partway, warn and continue to the page. Summaries already written are kept, and the next run finishes the rest.
7. **Open the page:** `visual --open`.
8. **Flags:**
   - `--no-narrate`
   - `--refresh`, to take a new copy even if the current one is recent
   - `--data-dir`, so the demo and tests can run it on made-up data
9. **Tests.** Run `start` end to end on the demo data. Assert that:
   - it prints no names or message text
   - a second run skips every step
   - a missing model skips only `narrate` and `ground`
   - an access failure exits with the instruction and runs nothing else
10. **Docs.**
    - The README's "Run it on your messages" becomes `uv sync`, the model fetch, `UV_OFFLINE=1`, then `conscience start`.
    - The individual steps stay documented in [setup.md](setup.md) for anyone who wants them.

### Done when

- On a Mac that has never run conscience, `conscience start`, one access grant and one restart lead to the page, with no other command typed.

---

## 5. Clear messages for common failures

### Problem

Today's messages are good when `doctor` is run, but many failures surface inside a step, as an exception, or not at all. Each failure below should get one plain message saying what happened and the one thing to do. It should be printed by `start`, by the step that hits it, and by `doctor`.

### Solution

One catalogue of failures in one module, used everywhere, each with a test that triggers it.

| Failure | How to detect it | Message and fix |
|---|---|---|
| No Full Disk Access | `chat.db` open fails with a permission error | Name the app; open the pane; "switch it on, Quit & Reopen, run again" |
| Access granted, app not restarted | Same error, right after the pane was opened by `start` | "macOS applies this after the app restarts: quit <app> fully (⌘Q) and reopen it" |
| Access given to the wrong app | Access fails, but `responsible_app()` differs from the app the user names, or a VS Code terminal versus Terminal | "Access goes to the app conscience runs inside: here that is <app>" |
| Contacts unreadable | `check_contacts_access` fails | "Names will show as phone numbers: the same Full Disk Access switch covers Contacts" |
| Copy is stale | `check_snapshot_fresh` | "Your messages have changed since the last copy: run `conscience start --refresh`" |
| Built data is stale | `check_memory_db_current`, `check_resolution_current` | "Rebuilding from the current copy" (`start` just does it) |
| Model server not running | No answer on the model's port | "Summaries skipped: start `OLLAMA_NO_CLOUD=1 ollama serve` in another window" |
| Ollama app's server, or cloud features on | Section 2 | `FAIL`: "Quit the Ollama app, then start the server with `OLLAMA_NO_CLOUD=1`" |
| Model not downloaded | Server answers, model missing | "Run `ollama pull qwen3.5:9b` once (7.6 GB), with the server running" |
| Port taken by something else | Port in use, not Ollama | "Something other than Ollama is using port 11434: <command>" |
| Too little memory for summaries | RAM under 16 GB | Warn before `narrate`: "This Mac has <n> GB; summaries need about 16 GB and may fail" |
| Intel Mac | `platform.machine()` | Stop in pre-flight: "Needs Apple Silicon: ONNX Runtime has no Intel macOS build" |
| `UV_OFFLINE` not set | Environment | "Set `UV_OFFLINE=1`, or uv may connect to check its downloads" |
| Data folder in a synced location | `check_data_dir_local` | As today |
| Partial history (Messages in iCloud, storage optimised) | Hard to be sure. Investigate whether the earliest message date, attachment rows without files on disk, or a Messages preference shows it | Warn, don't fail: "Your Mac may hold only part of your history; Messages › Settings › iMessage controls this" |
| Very little data | Under a few hundred messages after `ingest` | "Not enough history for shapes or summaries yet" |
| The network guard blocked something | Guard exception | Name what tried to connect; this is a bug to report, never something to switch off |

### Done when

- Every row has a test that triggers it and asserts the message.
- No failure in the list reaches the user as a Python traceback.

---

## 6. Testers

### Problem

Everything has been measured on one history: one Mac, 51 contacts, Canadian phone numbers, English texts, about 19,000 messages. The README says to expect rough edges. Nobody knows yet how it behaves on someone else's Mac, and the privacy design means nobody but the tester can look at their data.

### Solution

1. **Recruit 3–5 people you trust,** chosen to differ from your own history:
   - someone with Messages in iCloud and storage optimised
   - someone who texts in a language other than English, or in two
   - someone with a large history (100,000+ messages) or one going back many years
   - someone whose contacts are spread across accounts (iCloud and Google)
   - someone outside Canada, with different phone number formats
2. **Give them a counts-only report.**
   - **Built:** `conscience report` prints each step's result, totals, and what `doctor` and `verify` found, with no name, handle or message text, and doesn't rebuild what is already there ([testing.md](testing.md)). [testers.md](testers.md) is the guide to send with it, including the questions below.
   - The tester reads it and pastes it to you. That is the only thing that ever leaves their Mac, and they see all of it first.
3. **Ask the same questions every time:**
   - Did `conscience start` get you to the page without help? Where did you get stuck?
   - Of your top 20 people, are any missing, merged wrongly, or shown as a number?
   - Are the shapes right for the people you know best?
   - Are the places real? Any missing that you'd expect?
   - Read five summaries. Is any sentence not shown by the messages it cites?
4. **Write down what was found** in [milestone.md](milestone.md), counts only, the way the owner-run checks are recorded now.
5. **Don't take anyone's data.** No copies of databases, no screenshots of the page, no "just send me the file". If a bug needs real data to reproduce, rebuild the case on the demo data instead.

### Done when

- At least three testers have reached their own page.
- Each problem they hit is fixed or written down as a known limit.

---

## 7. Offline place lookup

**Built**, with these changes from the plan below:

- **Countries and regions come from GeoNames' full dump.** `countryInfo` and `admin1CodesASCII` have no coordinates. Regions had to come with this section: from cities alone, "Ontario" has one match, in California.
- **The list is in `~/Library/Caches/conscience/places`,** beside the embedding model, not in the data folder.
- **Many common names are ambiguous for now,** and have no position: London, Paris, Ontario and Georgia, but also Ottawa, Vancouver, Boston and Los Angeles, because smaller places share the name. About 4,400 of the list's 36,400 names belong to more than one place. Section 8 is what puts them on the map, so until then "done" below is met by a stated reason, not by coordinates.
- **Some towns under 15,000 people are in the list too.** Without them a name could look certain and be wrong: "Elmira" would be in New York, never Ontario.
- **Names GeoNames marks historic aren't found,** such as "Bombay".

The plan as it was written:

### Problem

- **Places have names but no coordinates.** M3 stores a place as a name (`toronto`) in `nodes` and `place_candidates`, with no latitude or longitude. A globe can't place them.
- **The concept used typed-in coordinates.** The demo's three places were entered by hand.
- **No online lookup.** Looking places up with a map service would send the names of places from someone's messages off the machine, which the project rules out.

### Solution

1. **Use GeoNames.** It is free (CC BY 4.0), downloadable, and covers world cities:
   - `cities15000`: every city over 15,000 people, roughly 30,000 rows, a few MB.
   - `countryInfo` and `admin1CodesASCII` for countries and states or provinces, so "ontario" and "japan" can be placed too.
   - `alternateNames`, filtered to the cities kept, for spellings and nicknames.
2. **Fetch it once, like the embedding model.**
   - Add `scripts/fetch_places.py`. It downloads the files, checks them against a SHA-256 in the repo and stores them in the data folder, so after setup nothing connects.
   - Don't pin GeoNames' own URLs: it rebuilds those files daily, so a hash of one stops matching the next day. Publish a dated extract, cut down to the columns and rows used, as a release of this repo, and pin that. CC BY allows it, with credit and a note that it was changed.
   - `doctor` gains a check that the files are present and match. Credit GeoNames in the README and on the page.
3. **Add a table** `place_coords`, holding:
   - `place` (the M3 name) and `geonameid`
   - `lat`, `lon`, `country`, `admin1` and the place's kind (city, region or country)
   - `score`, and `chosen_by` (`lookup` or `owner`)
   - It is rebuilt by `graph` and dropped with the other derived layers. Add it to [conscience/derived.py](../conscience/derived.py), or the existing test will fail.
4. **Match names.**
   - Normalise case and accents, then exact match on the name and its alternates.
   - Map the existing short forms (`ny`, `la`, `sf`, `dc`, `uk`, `us`, `eu` in [conscience/graph/ner.py](../conscience/graph/ner.py)) explicitly rather than by lookup.
   - Buildings and airports (spaCy's `FAC` label, such as "the airport") have no coordinates. Keep them in the graph, listed as "not on the map", rather than guessing.
5. **Check it.** A `verify` invariant: every kept place has coordinates, is marked ambiguous (section 8), or is marked not mappable. Nothing is silently left off the globe.
6. **Tests:**
   - A small fixture extract of GeoNames, so tests don't need the real files.
   - The demo's three places land within a few km of the right city.
   - The command prints no place names in its counts output.

### Done when

- Every kept place on the owner's data has coordinates, or a stated reason it has none.
- The demo's places come from the lookup, not typed-in numbers.

---

## 8. Ambiguous place names

**Built**, with these changes from the plan below:

- **Choices are in `places.toml`,** not `overrides.toml`. A change to `overrides.toml` makes `resolve` run again, which clears the summaries.
- **It asks more than the plan expected.** A wrong pin looks certain and an answer takes one keypress, so where the evidence isn't clear the likeliest place is offered first and not used.
- **The owner's address isn't read.** That would mean storing a new piece of personal data. Phone numbers' countries and the most-mentioned certain city are used.
- **`places --ambiguous` asks and saves the answer,** so no file has to be edited by hand. `places --change NAME` decides one again.

The plan as it was written:

### Problem

Many place names belong to more than one place, and some of the worst cases are in Canada:

- **London** (Ontario or England), **Kingston** (Ontario or Jamaica), **Victoria** (British Columbia or Australia), **Waterloo**, **Cambridge**, **Richmond**, **Windsor**, **Hamilton** (Ontario or New Zealand)
- **Vancouver** (British Columbia or Washington)
- **Georgia** (the country or the US state), **Paris** (France or Ontario)

A wrong pick puts someone's story on the wrong continent, and it looks certain on a globe.

### Solution

1. **Score the candidates.** For each name with more than one GeoNames match, score each on:
   - **Population:** log scale, so a capital beats a village but doesn't decide alone.
   - **Nearness to the owner's home region.** Home is inferred locally from three things:
     - the country most phone numbers carry (handles already record it: `CA` here)
     - the most-mentioned unambiguous city
     - the owner's own Contacts card address, if it has one (Contacts is already read, and nothing leaves the Mac)
   - **Context:** other places named in the same conversation. "London" next to "Toronto" and "the 401" means Ontario.
2. **Decide by the margin.**
   - If the best candidate clearly wins, use it, `chosen_by = lookup`.
   - If two are close, mark the place **ambiguous**. Keep it off the globe, or show it as unsure, until the owner decides.
3. **Let the owner decide, the way merges work now.**
   - Add `conscience places --ambiguous`. It lists each ambiguous name with its candidates and the evidence: counts, and the conversation snippets for the owner's own terminal only.
   - The choice is written to `overrides.toml` under a new `[places]` table (`london = "geonames:6058560"`). It survives a rebuild, as merges will.
   - `overrides.toml` is already fingerprinted ([conscience/resolve/overrides.py](../conscience/resolve/overrides.py)), so `doctor` notices when it changes.
4. **Tests** for each name listed above, with a home region in Ontario and a home region in England, checking that the pick flips the right way. Plus: a tie stays ambiguous, and an override always wins.

### Done when

- On the owner's data, no place is placed by a guess the margin doesn't support.
- Each ambiguous one is either decided by the owner or visibly marked as unsure.

---

## 9. The globe in `conscience visual`

**Built**, with these changes from the plan below:

- **The Earth image is inside a script.** A page opened from disk may not read the pixels of an image file beside it, so NASA's picture is in `earth.js` as text. The page's policy didn't have to change.
- **The checks run in a real browser.** Instead of a screenshot to compare, `tests/test_visual_browser.py` turns the globe to each of the demo's places in headless Chrome and checks where its light is. It also checks that the Earth's picture agrees with the coordinates, and that nothing is asked for.
- **Names conscience worked out are marked** "worked out from your messages, so it could be wrong", since section 8 places some by itself.
- **The graph is no longer below the globe.** They are two views of one window. **Open memory graph** flies from one to the other, and the globe can also open beside the graph.

Left to do: look at it on the owner's history. It has only been looked at on the demo.

The plan as it was written:

### Problems

- **The globe is a mock-up only.** It lives in a design file outside the repo, made for review. `conscience visual` still opens the existing graph and timeline page.
- **The mock-up breaks the offline rule.** It loads its fonts from Google Fonts and its Earth image from the design tool. The real page ([conscience/visual/page/](../conscience/visual/page/)) is built with no downloaded library and makes no network requests, so the globe has to work the same way.
- **The controls went.** The first concept let you click a place to turn the globe to it, with the people tied to it. Matching the reference screenshot removed that, so the current version has no controls.
- **The data will be thin.** The owner's history has 7 kept places for 250 people, so most of the globe will be dark. That suits the idea, but the page must not imply more than it knows.
- **The wording can overclaim.** A place in the messages is somewhere someone *mentioned*, not proof of where they live.
- **It hasn't been looked at.** The mock-up has only been checked by reading its code, not viewed in a browser.

### Solution

1. **Data.** [conscience/visual/export.py](../conscience/visual/export.py) adds to each place node:
   - `lat`, `lon`, the place's kind and `chosen_by` from section 7
   - an `unsure` flag from section 8
   - the people tied to it, with their counts and shapes

   It goes into `data.js` as today: owner-only, in the data folder, never in the repo.
2. **Assets bundled, nothing fetched.**
   - **Earth image:** NASA Visible Earth (public domain, about 270 KB) goes into `conscience/visual/page/`, credited on the page.
   - **Type:** system fonts only (`ui-serif`, which is New York on macOS, and `-apple-system`), not Google Fonts.
   - Extend the existing page test so it fails on any `http://` or `https://` reference in the page.
3. **The globe, as in the concept:**
   - stars, with a shooting star about every 10 seconds
   - the blurred Earth rising from the bottom, with its halo and grain, turning west to east
   - "conscience" above the headline, in dark mode

   It's drawn on a canvas with the code from the mock-up, which is already library-free.
4. **Controls back:**
   - A list of places, as real buttons that work from the keyboard, below or beside the headline. Choosing one turns the globe to it and shows the people tied to it, their shapes and a link into the existing timeline for each.
   - Unsure places carry a "not sure where this is" note and the command to settle it.
   - Places with no coordinates are listed, not hidden.
5. **Honest wording.**
   - Headline: "Your people, and the places you share".
   - The place panel says "named in your messages" and counts who named it.
   - When a place rests on one person's words, say so, as `verify` already does ("places only one person named").
6. **Behaviour:**
   - If the system's reduce-motion setting is on, the globe and stars hold still and there are no shooting stars.
   - Animation pauses when the globe is scrolled out of view or the tab is hidden.
   - The existing graph and timeline stay below the globe, unchanged.
7. **Tests**, in [tests/test_visual.py](../tests/test_visual.py):
   - The export carries coordinates for the demo's three places.
   - The page has no external references.
   - Places without coordinates are still listed.
   - A headless Chrome screenshot of the demo page, the method [milestone.md](milestone.md) already uses for M8, checks that the globe and the three places draw.
8. **Look at it.** On the demo, then on the owner's data. Tune the blur, the globe's height, the star brightness and the spin speed by eye.

### Done when

- `conscience visual --open` on the owner's data opens to the globe, with the 7 places in the right spots (or marked unsure).
- Clicking each place shows the right people, and the page makes no network request.
