# Design

What each file does, the choices behind it, and the reason for each threshold. [architecture.md](architecture.md) explains how the stages fit together, [structure.md](structure.md) lists where files live, and [milestone.md](milestone.md) holds the full measurements. The comments in the code are short on purpose: the longer reasons are here.

"Here" and "this history" mean the owner's own message history, the only real one conscience has been measured on. A threshold's reason says when it was **measured**, **calibrated** on made-up data, or a **judgement**: a sensible choice nobody has tested against alternatives. The judgements are the ones to question first on someone else's history. A test (`tests/test_design_doc.py`) checks that every source file appears here and that every value in the tables is the value in the code.

- [Rules that hold everywhere](#rules-that-hold-everywhere)
- [Foundations](#foundations)
- [M1: reading messages](#m1-reading-messages)
- [M2: handles to people](#m2-handles-to-people)
- [M3: the graph](#m3-the-graph)
- [M4: how a relationship changed](#m4-how-a-relationship-changed)
- [M5: which messages to narrate](#m5-which-messages-to-narrate)
- [M6: the summaries](#m6-the-summaries)
- [M7: checking the summaries](#m7-checking-the-summaries)
- [M8: the page](#m8-the-page)
- [Made-up data](#made-up-data)
- [Scripts](#scripts)

## Rules that hold everywhere

1. **Never merge, attribute or repair on a guess.** Two people wrongly merged look fine in every total and corrupt every number after. So uncertain things are suggested, recorded as unknown, or refused with a reason.
2. **Record what is missing.** A silence in the data can mean nobody spoke, or that the source lost the messages. Those must never look the same, so losses are written down.
3. **Derived tables can't outlive what they came from.** Rebuilding a stage drops everything built on it. Only work that is expensive or can't be redone is kept (embeddings, the judge's answers, the owner's labels), and it is filed by content, never by message id, because `ingest` hands out new ids.
4. **The database enforces the important rules.** An edge without evidence or a sentence without a citation is refused by a constraint, so no later code can store one.
5. **A list lives in one place.** Allowed values, table names and step order are each written once and imported. Second copies have drifted here before.
6. **A check works from the source, not from the table it checks.** Otherwise a bug can vouch for itself.
7. **Invariants fail the run; reviews are for the owner.** Each `verify.py` separates facts that must hold from judgements only a person can make.

## Foundations

### `conscience/__main__.py`
The command line. It installs the network guard before doing anything else, so every command runs offline. Commands print counts; the ones that print names or text are separate and say so.

- If something is missing, it names the *earliest* step that hasn't run. Naming the step that failed once sent people round in a loop.
- `ingest` hashes the snapshot before and after reading it. If it doesn't match its manifest, nothing is read; if it changed during the read, the ingest isn't recorded as being of any snapshot.
- `ingest` fails if it could read less than 98% of the messages that should have text. The target is the milestone's; this history reaches 99.78%.
- Showing a result never rebuilds it.

### `conscience/db.py`
Where data lives and how it is opened. Snapshots open read-only in SQLite itself, so a bug fails loudly instead of changing source data. `memory.db` is the only store that is written.

The data folder is outside the repo, because a repo often sits in `~/Documents`, which many Macs sync to iCloud. A synced folder is refused, with links resolved first, since a copy there would upload the whole history. Files are private to the owner: read-only copies are still readable by others unless that is closed too.

### `conscience/derived.py`
Every derived table, in teardown order. It exists because keeping these names in several places broke `ingest` and `resolve` four times, each with an unhelpful foreign key error. A test compares the list with every table the layers create.

### `conscience/unfinished.py`
Which steps started and haven't succeeded since. A table being there doesn't mean its step worked: `ingest`, for example, saves its tables and then checks them. Each step is recorded before it runs and cleared only on success, so an error, Ctrl-C or a crash makes `start` run it again. Later steps are recorded with it. No record means nothing is known to be wrong, so an older `memory.db` isn't needlessly rebuilt, which would clear its summaries.

### `conscience/netguard.py`
Makes any connection or DNS lookup outside this Mac raise an error. Loopback stays open for the local model. It only covers Python's own sockets: a native library can bypass it, which is why `scripts/netlog.py` checks from outside.

### `conscience/doctor.py`
Checks the Mac and the data, with a fix for every failure.

- The app to grant access to is found by walking up from this process to the outermost app. A terminal inside VS Code gets its access through VS Code.
- "No database" and "not allowed to look" are kept apart: a database is only called missing if its folder could be listed.
- Freshness compares source times, not when the copy was made: whole-second rounding would make a new copy look stale. A stale copy is only a warning, because Messages writes constantly.
- A local model server that can't be confirmed private is a failure, not a warning.

### `conscience/failures.py`
Every failure a user can meet, each with one message and one fix, so `start`, the steps and `doctor` don't contradict each other. [troubleshooting.md](troubleshooting.md) is the same list, and a test keeps them matched.

| Threshold | Value | Why |
|---|---|---|
| `LITTLE_HISTORY` | `300` | Judgement. Below this, few relationships can pass the shape thresholds, so it warns that the page will be sparse. |

### `conscience/start.py`
One command from nothing to an open page. It skips a step only if its table is there, it last succeeded, and nothing below it was rebuilt. Summaries are optional: if the model fails, the page is still written. A blocked network connection is never treated as optional.

macOS has no way to ask for Full Disk Access, so `start` opens the settings pane and stops. It notes when it did, and compares that with when the app started: this tells "not restarted yet" from "switched on for the wrong app".

| Threshold | Value | Why |
|---|---|---|
| `MIN_MACOS` | `14` | The oldest version supported. |
| `SUMMARY_RAM_GB` | `16` | Judgement: room for a 7.6 GB model beside everything else. It warns and doesn't stop. |
| `BASE_SPACE` | `400 * 2**20` | Bytes. The models, the environment and an empty build. |
| `SPACE_PER_MESSAGE` | `4 * 2**10` | Bytes. The copy and `memory.db`, measured on this history. |

### `conscience/report.py`
What a tester sends back: counts, step results and check names. [testers.md](testers.md) is the tester's side of it.

- It runs only steps that are missing or didn't finish, and those built on them. A step that is out of date is marked, along with everything built on it, and left alone, because rebuilding clears the summaries. `--rebuild` runs every step, for timings.
- The page is written only if there is none, or with `--rebuild`. One made with `visual --messages` keeps its messages when it is rewritten; any other page is never given them. Every report compares each of the page's files with what would be written from `memory.db` now, under the generation the page was saved with. So a page left behind by an earlier run is marked out of date until it is written again, as is one with a file missing, damaged or from another export, and rebuilding a step with the same result doesn't mark it.
- `doctor`'s checks are given by name only: their details hold folder paths and error text. `verify`'s details are written as counts, so they are shown.
- A failed step gives the kind of error and where in the code, never the message, which can quote a phone number. The full log stays in the data folder, private to the owner, until a report runs that step and it passes.
- Text that varies is also searched for every name, handle and place in `memory.db`, and left out if it holds one. This is a safety net for a mistake in a later check, not the main protection. The report's fixed words aren't searched: Macs come with an "Apple Inc." contact, which would hide the chip's name.
- Names match as written, so "Will" doesn't hide "will". Places match in any case, because they are stored in lowercase. Names in scripts without spaces between words match anywhere in the text.

### `conscience/messages.py`
The rules for filtering one person's messages, shared by the terminal script and the page so they always agree. Days are whole local days, the last included. Text is matched with Python's `casefold`, because SQLite only ignores case for English letters and its `LIKE` treats `_` as a wildcard.

## M1: reading messages

[engineering.md](engineering.md) tells this story in more detail.

### `conscience/sources/base.py`
The contract for any message source. Nothing after it knows which app a message came from, so another app would be one new file. Phone numbers and emails are kept in a universal form so people can be matched across sources.

### `conscience/sources/imessage.py`
Everything specific to Apple.

- Reactions and system notices are counted, not treated as messages.
- Dates are seconds in old rows and nanoseconds in new ones. The size of the number says which: 10¹¹ separates them for any date from two minutes into 2001 to the year 5000.
- Some messages lose the link to their chat. Group messages always carry a room name and direct ones never do, so one without it was direct, and is re-linked only if exactly one chat fits.
- One room name can mean both an iMessage and an SMS chat. A message is only placed in the one on its own service; otherwise its room stays unknown.
- Apple lists only current group members, so people who posted and left are added back as former members.
- A message with no date is skipped and recorded. Read as zero, it would land in 2001.

### `conscience/sources/attributed_body.py`
Reads text stored only in Apple's binary format, which is the older "typedstream" and not the plist most advice describes. If the library rejects a message, a fallback reads the bytes directly. The fallback insists on the exact bytes around the text: searching loosely could return the wrong text from a damaged message.

### `conscience/ingest/pipeline.py`
Writes any source into `memory.db`, in one transaction, so a failed run leaves the last good tables. When the table layout changes, `SCHEMA_VERSION` goes up and the data is rebuilt, not migrated, since all of it can be derived again.

## M2: handles to people

A handle is a phone number, email or other address a message came from.

### `conscience/resolve/state.py`
Records which Contacts copy and which corrections were used, so a change in either is noticed even when no message changed.

### `conscience/resolve/handles.py`
Turns each handle into one standard key with its kind in front, such as `tel:` or `mailto:`, so different kinds can't collide. Numbers typed without a country code use the region the source recorded. Senders with up to 6 digits are short codes, not people. A handle that fits nothing is kept as unknown, since calling a person a service would silently drop them.

### `conscience/resolve/contacts.py`
Reads names from Contacts, never writes. Numbers go through the same standard form as messages, or `(613) 555-0123` would never match `+16135550123`. Contacts here are sparse, so many people staying unnamed is expected.

### `conscience/resolve/people.py`
Builds one person per human. Only a shared contact card merges two handles.

- The same person saved in both iCloud and Google has two cards. They are *proposed* as one if they share a handle, a name and a kind and come from different accounts. Two people with one name can share a family number, so the owner confirms.
- Only direct messages count as two-way. A group message is addressed to the room; crediting it to each member would turn one message into eight.
- Some sent messages have lost their recipient. They are counted as an upper bound on what a relationship could be missing, never assigned.

| Threshold | Value | Why |
|---|---|---|
| `UNATTRIBUTED_WINDOW` | `86_400` | Seconds: a day either side is close enough to be the same conversation. Judgement. |

### `conscience/resolve/suggest.py`
Suggests merges Contacts can't prove. Behaviour is weak evidence, so it only ranks pairs and shows its working. Two handles active in the same group at the same time are different people, which ends the matter. Timing alone never suggests a match, because most unrelated pairs also don't overlap.

Points: one handle stopping as the other starts in a shared group, 2 (counted once, however many groups); at least half their group contacts in common, 2, or a quarter, 1; activity that doesn't overlap, 1; at least 50 messages each, 1. The last two only add to one of the first two.

| Threshold | Value | Why |
|---|---|---|
| `MIN_MESSAGES` | `10` | Below this, any pattern is noise. Judgement. |
| `HANDOFF_MAX_GAP_DAYS` | `180` | A longer gap doesn't look like someone changing number. Judgement. |
| `MIN_SCORE` | `2` | One weak sign isn't enough to show a pair. |

### `conscience/resolve/overrides.py`
The owner's corrections, in a plain TOML file that can't run code and lives with the data. A malformed file or misplaced setting is an error, never ignored. Handles can't be merged into the owner's own identity, which would hide that person.

### `conscience/resolve/verify.py`
Checks that every handle has exactly one person and that totals match the messages. Its thresholds only decide what to ask the owner about; all three are judgements.

| Threshold | Value | Why |
|---|---|---|
| `HIGH_VOLUME` | `100` | An unnamed person with this many messages is worth naming. |
| `ONE_WAY_VOLUME` | `20` | Below this, a lopsided count means nothing. |
| `REPLIES_TO_A_SERVICE` | `5` | A "service" you answer this often is probably a person. |

## M3: the graph

### `conscience/graph/schema.py`
The tables. An edge must cite messages. An undirected edge is stored once, because storing it both ways double-counts it.

| Threshold | Value | Why |
|---|---|---|
| `EVIDENCE_SAMPLE` | `20` | Message ids kept per edge, spread from first to last. One edge can have thousands behind it, and copying them all would fill the database. The true count is stored beside them. |

### `conscience/graph/build.py`
Builds people, places and three kinds of edge: a direct message, both posting in one group, and a person naming a place. Sharing a group is a separate kind because counting it as conversation would make every acquaintance in a busy group a close friend. Where the owner's side was lost, a gap is written, so it can't read as "never replied". A place nobody can be shown to have named gets no node.

### `conscience/graph/ner.py`
Finds places with spaCy, then throws most of them away. The model learned from news writing, and texts here average 26 characters, often in lowercase, so its output is a list of guesses. Every rejection keeps its reason: `conscience places --rejected` shows them.

A candidate is dropped if it is a contact's name (the most common mistake), an ordinary word, more often a person than a place, never capitalised, or never used after a word like "in" or "at". Companies are left out because brand names would flood the results.

| Threshold | Value | Why |
|---|---|---|
| `MIN_MENTIONS` | `3` | Below this, one typo becomes a place. The strict filters cut this history's places from 16 to 7; two more would pass at 2 mentions. |
| `MIN_LENGTH` | `3` | Keeps out words like "hi". A short list ("ny", "sf") is allowed through to the other rules. |
| `MIN_PLACE_RATE` | `0.25` | The word must be a place in a quarter of its uses. One word was written 112 times and called a place 6 times: a word, not a place. |

### `conscience/graph/gazetteer.py`
Which place list is used, pinned by size and hash, and how it is read. It never downloads. The list sits beside the embedding model and not in the data folder: it isn't personal, and the demo, which has its own data folder, reads the same copy.

### `conscience/graph/locate.py`
Gives each kept place a position, or the reason it has none. A wrong pick looks certain on a map, so a name that could be two places is placed only if the owner says which, or if `choose.py` finds evidence that clearly favours one. Otherwise it is marked ambiguous.

- A place's own name is tried first, and its other names only if nothing has that name. "Waterloo" is also an old nickname for Austin, Texas.
- A much larger place that also goes by the name puts it in doubt. Without this, "Holland" would be placed in Michigan with certainty, because the list calls the country "The Netherlands". The cost is that Kanata, a suburb of Ottawa, becomes ambiguous: it is also another name for Canada.
- Matches close together are one place, and the city is used: Singapore is both a country and a city.
- `KNOWN` settles short names by hand ("ny", "uk", and "usa", which is also in Japan and Tanzania). "New York" is there because only the state has exactly that name; the list calls the city "New York City".
- Buildings, and areas too large for one point such as the EU, are never placed.
- The owner's choices are applied first, and win even over a name with one match. They and the certain names are the evidence for the rest. A place that `choose.py` settled is never evidence for another, so one guess can't support the next.
- `place_options` holds every place a name could be, likeliest first, for `ask.py` to offer.
- `place_lookup` records which list and which choices were used, so `start` and `verify` can tell when to look again.
- Without the list, the graph still builds, and `verify` says what is waiting. `places --locate` does the lookup alone, and `start` runs it by itself once the list is there. Rebuilding the graph would mark the summaries unfinished, though only positions changed.

| Threshold | Value | Why |
|---|---|---|
| `SAME_PLACE_KM` | `50` | Judgement. Wide enough for a country and its only city: Singapore's two entries are 10 km apart, Luxembourg's 16. The province and city of Quebec are 580 km apart and stay ambiguous. |
| `MUCH_LARGER` | `10` | Times the population. Judgement for the factor: at 10, 253 of the list's 36,400 names are caught, "Holland" among them. |
| `SMALL_TOWN` | `15_000` | People. The size below which a town is in the list only to put a name in doubt. Without it, 408 names moved to a small town: "Bruges" went to one in France. |

### `conscience/graph/choose.py`
Decides which of several places a name means, or that it is too close to call. Each place gets a score, and the best is used only if it leads every other by `MARGIN`. The scores are in powers of ten, so a lead of 1 means ten times as likely.

- **Size:** the power of ten of its population.
- **Home:** the country of the owner's own number, or else of more than half the numbers they write to, and the city there they name most. Together these add at most 1, so living near a place never settles its name against one just as large.
- **Places named with it:** the certain places named in the same chat within a day. Home is left out: someone in Toronto names Toronto beside everything. One day of this isn't enough, because "flying from Guelph to London" could mean England.
- **Another name** makes a place harder to pick, but not easier to rule out. "Odessa" is a city in Texas, and also a spelling of Odesa in Ukraine.

So for someone in Toronto, "London" is asked about, with Ontario's offered first. It is placed in Ontario only if they often name somewhere like Guelph with it.

**How often it is wrong.** 110 shared names were each given a meaning for someone living in Ontario, England, Texas, Australia and India, or "ask" where nobody could be sure. 27 more cases name other places beside them. One person's judgement, written down before the scoring was run on them, and public names only (`tests/fixtures/meant.tsv`, `meant_beside.tsv`). `tests/test_choose.py` checks these figures.

| Names | Placed rightly | Placed somewhere else | Placed, but should ask | Asked, rightly | Asked, but was clear |
|---|---|---|---|---|---|
| Used to set the numbers | 45 | 0 | 3 | 46 | 18 |
| Held out, first run | 96 | 4 | 4 | 82 | 84 |
| Held out, after the fix | 95 | 0 | 4 | 82 | 89 |
| Written after that, before the fix was run on them | 40 | 0 | 5 | 88 | 62 |

- **The first held-out run found a flaw:** "Odessa" went to Texas for everyone. The last row is the fair test of the fix.
- **It asks about nearly half the names whose meaning is clear.** That is the price of `MARGIN`, and each costs one keypress.
- **Four of the last row's five** put "Delta" in Nigeria's Delta state, which counts everyone living there. The numbers weren't changed for it, because that would have used up the last fair test.
- **It can only weigh places in the list.** The list has no English counties, so "Surrey" has one match, in British Columbia, and is placed there even for someone in England. "Sudbury" never weighs Ontario's, which the list calls Greater Sudbury, though it is offered last. `places --change` can set a wrong place aside, but can't add one the list doesn't have. `places` marks each place settled this way as "(worked out)", so the owner can check it.

| Threshold | Value | Why |
|---|---|---|
| `MARGIN` | `1.0` | Ten times as likely. Judgement: a wrong pin looks certain, and asking is cheap. |
| `COUNTRY` | `0.5` | With `NEAR`, no more than `MARGIN`, so home alone can't decide between equals. From a grid of 972 settings on the first row's names: all of those with the fewest mistakes had `NEAR` at 0.5, and most had this at 0.5. |
| `NEAR` | `0.5` | As above. |
| `BESIDE` | `2.0` | From the same grid. What people name together says more than where they live. |
| `OTHER_NAME` | `2.0` | From the same grid, where 1.5 to 2.5 did about equally well. |
| `REGION` | `0.5` | A region's population is everyone in it, so it would beat its own cities. The grid did as well with 0, but then "Victoria" leans further toward the Australian state for a Canadian. |
| `FADE_KM` | `500` | Nearness falls to about a third over this distance. From the same grid; 300 asks more. |
| `FEWEST` | `1_000` | People, for a place whose population the list doesn't know. |
| `BESIDE_SECONDS` | `86_400` | A day either way. Judgement. |
| `ENOUGH_DAYS` | `3` | Days with a place named beside it before that counts in full, so one trip doesn't decide. Judgement. |

### `conscience/graph/choices.py`
The owner's choices, in `places.toml` in the data folder: which place a name means, or "none" for none of those offered. They aren't in `overrides.toml`, because `resolve` has to run again when that changes, and that clears the summaries. Choosing a place changes only positions. A file that can't be read is an error and is never overwritten.

### `conscience/graph/ask.py`
Asks the owner about each ambiguous name, most mentioned first, with up to three of the messages that name it. Asking costs one keypress, and a wrong pin looks certain on a map, so anything unclear comes here. "None of them" is an answer too, because the list leaves out most towns under 15,000 people: Paris, Ontario isn't in it. Each answer is saved as it is given.

| Threshold | Value | Why |
|---|---|---|
| `SHOWN` | `8` | Places offered at once. Judgement: a screen's worth. `m` shows the next ones, numbered on, because 120 of the list's names have more: Belmont has 17. |
| `SNIPPETS` | `3` | Messages shown for each name: the first, a middle one and the last. |

### `conscience/graph/verify.py`
Checks that cited messages exist, that weights match M2, that every recorded loss is a gap, and that every place has a position or a reason it has none.

| Threshold | Value | Why |
|---|---|---|
| `WEAK_EVIDENCE` | `1` | A place only one person named is thin: worth a look. |
| `ISOLATED_SHARE` | `0.5` | More than half of people having no edge suggests a problem. Judgement. |

## M4: how a relationship changed

No language model is used here.

### `conscience/signal/frequency.py`
Counts messages per week for each relationship. Empty weeks are written down, since silence is the thing being measured. Direct and group messages are separate series. Everyone gets a row saying whether they qualify and why not, so a wrong exclusion can be seen.

| Threshold | Value | Why |
|---|---|---|
| `MIN_MESSAGES` | `50` | Below this there are events, not a pace. Judgement. |
| `MIN_ACTIVE_WEEKS` | `12` | 50 messages in two weeks is a burst, not a shape. Judgement. |

### `conscience/signal/changepoints.py`
Finds when a pace changed and names the shape: steady, faded, new, reawakened or seasonal.

- **It asks whether a week had any message, not how many.** Weekly counts are very bursty (variance about 20 times the mean), so counting finds a "change" at every burst. A friendship isn't closer in a week someone sent forty photos.
- **It was calibrated on made-up series** with the same statistics as the real ones. Tuning on real relationships would have meant reading them. Three ways of reading a week, two costs and ten penalties were compared: this one scored 67%, the next best 61%. The tables are in [milestone.md](milestone.md), M4.2.
- **It runs its own fast version of the method** and matches the `ruptures` library break for break, doing the library's exact arithmetic wherever two answers are too close to call.
- **Seasonal is checked first, year by year.** From the detected stretches alone, only 25% of seasonal relationships were found and the rest were called faded; comparing years finds 75%.

| Threshold | Value | Why |
|---|---|---|
| `PENALTY` | `1.2` | Calibrated. How much better a split must be to count, scaled to each relationship's own variation so quiet and chatty ones are judged alike. |
| `MIN_SIZE` | `4` | Weeks. Nothing shorter is a phase. |
| `OFF_RATE` | `0.08` | A stretch active in fewer than 8% of weeks is quiet. Calibrated: at 5%, stray messages before a relationship began made "new" look "reawakened". |
| `MIN_ACTIVE` | `2` | One message isn't a phase. Without this, one stray text turned "new" into "reawakened" in 23 of 60 test series. |
| `MIN_QUIET` | `12` | Weeks of silence before a relationship has faded or paused. A gap in the middle once needed only 4, and a busy relationship was called "reawakened" after 8 weeks off. Requiring 12 everywhere raised accuracy on unseen made-up series from 82% to 86%. |
| `MIN_LEAD` | `12` | The same length of silence at the start, before one is "new". |
| `SEASON` | `52` | Weeks in a year. |
| `SEASON_SLACK` | `6` | Weeks a yearly burst may shift. |
| `MAX_BURST` | `13` | Weeks. Longer is a phase, not a yearly burst. |
| `SEASON_WINDOW` | `8` | Weeks: the same stretch of each year. |
| `SEASON_SHARE` | `0.7` | That stretch must hold 70% of active weeks, in at least three years. It never wrongly called one seasonal in calibration. |

### `conscience/signal/shapes.py`
Runs the detector and stores each change with the last message before it and the first after, so anyone can check it. The current week is left out: it is unfinished, and would make every relationship look like it is dropping off.

### `conscience/signal/display.py`
Shows shapes to the owner. The small chart draws what the detector reads (weeks with a message), not message counts, so the owner judges what it actually saw. Name search is done in Python so that "élise" finds "Élise".

### `conscience/signal/verify.py`
Checks that every week is present and every change cites the right messages. The expected number of weeks comes from the messages, not from the table: a table missing its empty weeks would otherwise pass.

| Threshold | Value | Why |
|---|---|---|
| `BUSY` | `5` | This many changes or more in one relationship is worth a second look. Judgement. |

## M5: which messages to narrate

### `conscience/retrieve/windows.py`
Cuts conversations into small groups of messages, because "lol" alone means nothing. A direct conversation is everything between you and one person, whichever app or number was used. New messages change at most the last two windows, so earlier work is reused.

| Threshold | Value | Why |
|---|---|---|
| `SESSION_GAP` | `3600` | Seconds. Measured: 88% of messages follow the last within an hour, and waiting 12 hours only reaches 93%. |
| `WINDOW` | `5` | Messages at most: enough for context, short enough to be about one thing. Judgement. |
| `MIN_WINDOW` | `3` | The last two windows are balanced so none is left with one or two messages. |

### `conscience/retrieve/model.py`
Pins the embedding model, which turns text into numbers that can be compared for meaning. Its files are checked by hash on every load, because a different file would quietly spoil every stored result. Nothing here downloads.

| Threshold | Value | Why |
|---|---|---|
| `DIM` | `384` | Fixed by the model. |
| `MAX_TOKENS` | `256` | Fixed by the model: longer text is cut. |

### `conscience/retrieve/wordpiece.py`
Splits text into the pieces the model expects. Written here because the usual package brings in a client for downloading from the internet. A test holds it to the original's output, piece for piece.

### `conscience/retrieve/embed.py`
Runs the model on the CPU with ONNX Runtime, about 15 MB instead of several hundred for PyTorch. Its built-in reporting to Microsoft is switched off every time; neither the network guard nor `lsof` could see it. Results are stored by the text they came from and removed once no window needs that text.

| Threshold | Value | Why |
|---|---|---|
| `BATCH` | `256` | Saved after each batch, so an interrupted run keeps its progress. |

### `conscience/retrieve/index.py`
Holds every window in one table in memory. With a few thousand windows, comparing against all of them takes under a millisecond, so a search index would only add upkeep.

### `conscience/retrieve/select.py`
Picks the windows that tell a relationship's story: the first, the busiest stretch, either side of each change, the latest, and any that name a place. The kinds take turns. When they competed for the spare places, the busiest stretch took 132 of 200. Within a turn, it takes the window that says the most and is least like those already picked.

| Threshold | Value | Why |
|---|---|---|
| `K` | `8` | Windows per relationship, so at most 40 messages to summarize. Judgement. |
| `EARLIEST` | `3` | How many windows count as "first". Judgement. |
| `LATEST` | `3` | The same, for the most recent. |
| `BUSIEST_WEEKS` | `4` | A month is a stretch, not one loud week. Judgement. |
| `SUBSTANCE_WORDS` | `25` | Words that make a window "full". Measured: the median full window here has 23. |
| `ONE_SIDED` | `0.5` | A window with only one of you in it counts half. Judgement. |
| `LAMBDA` | `0.7` | 70% on how much a window says, 30% on being different. Judgement. |

### `conscience/retrieve/run.py`
Runs the three parts together. The slow part happens between two transactions, and new picks replace the old only once they pass every check, so a failed run never loses the last good ones.

### `conscience/retrieve/display.py`
Shows the owner one person's picks, oldest first, with the reason for each.

### `conscience/retrieve/verify.py`
Checks that every message is in one window and every pick's reason is true. It works out the candidates itself, so a bug in the picker can't approve its own work.

| Threshold | Value | Why |
|---|---|---|
| `THIN` | `0.3` | Below this average, picks are mostly lone short messages: worth a look. Judgement. |

## M6: the summaries

### `conscience/narrate/llm.py`
The local model: which build, and proof that it is private. The build is pinned by its digest, because a later download under the same name would change every summary without saying so.

Answering on this Mac isn't enough, since the Ollama app's own server also contacts ollama.com. So before *every* request, conscience looks up the process on the port, and only the user's own `ollama serve` with `OLLAMA_NO_CLOUD=1` is used. The app's server is recognised by its parent process, because both can be the same program. This protects against a server started the wrong way, not one built to deceive.

| Threshold | Value | Why |
|---|---|---|
| `OPTIONS["temperature"]` | `0.2` | Low, so the same question gets nearly the same answer. |
| `OPTIONS["num_ctx"]` | `8192` | Ollama's default is smaller and silently cuts long prompts. |
| `OPTIONS["num_predict"]` | `512` | Small models drift over long answers. |
| `THINK` | `False` | With "thinking" on, the model used all 512 tokens before answering and returned nothing. |

### `conscience/narrate/prompt.py`
What the model is asked. It sees only numbered, dated messages: not the detected shape, nor why a window was picked. A hint like "before it went quiet" would invite a sentence no message supports. Numbers are short and local, so citing something it wasn't shown is easy to catch. Every wording has a version, held to a hash by a test.

| Threshold | Value | Why |
|---|---|---|
| `MAX_CHARS` | `300` | A longer message is cut, and says so, to keep the prompt within the model's input. Judgement. |

### `conscience/narrate/parse.py`
Keeps only lines that are one sentence ending in valid citations. A bad line is refused, never repaired: adding a citation would record a source the model didn't use. Only layout, such as a leading bullet, is forgiven.

| Threshold | Value | Why |
|---|---|---|
| `MIN_WORDS` | `3` | "Yes. [3]" says nothing about anyone. |

### `conscience/narrate/generate.py`
Asks, keeps the first attempt whose lines are all valid, or else the one with the most valid sentences. Refused lines from every attempt are recorded, because hiding them would flatter the model. It asks again only if the prompt or model changed. If the messages change while the model is answering, the answer is dropped.

| Threshold | Value | Why |
|---|---|---|
| `ATTEMPTS` | `3` | Enough to recover from a bad answer without asking forever. Judgement. |
| `SEED` | `1729` | Arbitrary but fixed: runs repeat, and each retry adds one so it differs. |

### `conscience/narrate/display.py`
Shows the owner each sentence above the messages it cites, then what was refused and why.

### `conscience/narrate/verify.py`
Checks that every sentence cites messages the prompt showed. Whether a sentence is *true* is M7's question.

## M7: checking the summaries

[results.md](results.md) has the outcome: the checker disagrees with the owner too often to be trusted on real sentences, and says so.

### `conscience/ground/evidence.py`
Pairs each sentence with its messages exactly as the model saw them, not as they read now. Each pair has a key that survives rebuilds, so the owner's labels aren't lost.

### `conscience/ground/checks.py`
Decides whether each sentence is supported. Similarity comes first and can only *reject*. "You grew close" and "you drifted apart" are about the same thing, so being similar doesn't make a sentence true. The local model judges the rest. High similarity used to be enough to accept a sentence, which let through 30 of the 36 planted falsehoods the judge had caught.

| Threshold | Value | Why |
|---|---|---|
| `LOW` | `0.30` | Provisional: roughly where off-topic text falls for this model. Replaced by a fitted value once there are 50 labels. |
| `BAR` | `0.85` | The agreement with the owner the milestone set as passing. It must also beat calling everything supported. Not met. |

### `conscience/ground/judge.py`
Asks the local model, yes or no, whether the cited messages show a sentence. Any other answer leaves it undecided. Messages are shown under their dates: without them, it rejected 53% of the accepted sentences that mention a time, against 38% of the others. The judge is also the model that wrote the sentences. That weakness is stated, and the owner's labels are the check on it.

| Threshold | Value | Why |
|---|---|---|
| `SEED` | `7` | Arbitrary but fixed, so answers repeat. |

### `conscience/ground/gold.py`
The owner's own labels, the only ground truth. Labelling never shows what the checker thought, which would pull the answer toward it. The question is whether the *messages* show a sentence, not whether the owner knows it to be true. A label counts only for the same sentence with the same messages shown.

| Threshold | Value | Why |
|---|---|---|
| `MINIMUM` | `50` | Fewer labels can't be split into two useful halves. |
| `TARGET` | `100` | The top of the milestone's 50–100. |

### `conscience/ground/calibrate.py`
Fits the similarity cut on half the labels and scores it on the other half; scoring on the same half would only measure memory. Each label's half is fixed by its key, so it can't be chosen. It weighs both kinds of label equally: when 7 of 94 were "not shown", calling everything supported scored 93% and caught nothing. Ties go to the lowest cut, leaving more to the judge.

| Threshold | Value | Why |
|---|---|---|
| `NEVER_BELOW` | `-1.0` | A cut that switches similarity off, so the judge decides everything. |

### `conscience/ground/trial.py`
Compares other ways of asking the judge against the labels. It never changes what `ground` asks: a better wording is adopted by hand, under a new version.

| Threshold | Value | Why |
|---|---|---|
| `THINK_TOKENS` | `4096` | Room to reason: 512 ran out before any answer. |

### `conscience/ground/display.py`
Shows the owner what the checker caught and where it disagreed with them. Its mistakes describe it as much as its catches.

### `conscience/ground/verify.py`
Checks that each verdict follows from its stored inputs and is about the sentence as it reads now.

## M8: the page

### `conscience/visual/export.py`
Gathers what the page shows. Fading is worked out here, not in the browser, so tests can check it.

Each place carries its position and full name, or the reason it has no position, and who named it. A name still waiting for the owner to decide is marked unsure.

| Threshold | Value | Why |
|---|---|---|
| `ACTIVE_WINDOW` | `8` | Weeks. Long enough to bridge a quiet fortnight, short enough to show a fade. Judgement. |

### `conscience/visual/explore.py`
Writes every message for the page's search, only with `--messages`, because it is the whole history.

| Threshold | Value | Why |
|---|---|---|
| `CHUNK` | `5000` | Messages per file: a few hundred KB, loaded only when needed. |

### `conscience/visual/__init__.py`
Writes the page. It refuses to write through any kind of link, which could lead out of the private folder and into a synced one. Files are swapped into place whole, and each export is marked, so an old open page asks to be reloaded and never opens the wrong message. Without `--messages`, files from an earlier full export are deleted.

### `conscience/visual/page/index.html`
The page's markup, with a policy that forbids fetching anything.

### `conscience/visual/page/view.js`
The page's two views, the globe ("home") and the graph, in one window over the same stars. `CONSCIENCE_VIEW.go()` is the only way between them, and each switch fires `viewchange`. The hidden view keeps its size, so the graph is laid out before it is seen. A link to someone opens straight on the graph.

### `conscience/visual/page/app.js`
The graph, timeline and side panel, with no libraries. Text is only ever inserted as text, so a message can't become code. The layout is worked out once and comes out the same every time; it is redone 200 ms after the graph's own space stops changing, whether the window or a side column changed it. A name that has no room on the right of its circle goes on the left. The panel is hidden until someone is chosen; closing it puts the keyboard back on them. Playing through time pauses when you leave the graph, for the globe or for Messages, and stays on the week it had reached.

### `conscience/visual/page/explore.js`
The message search. It loads files as needed and draws 100 messages at a time, so a very long history stays usable. It follows the rules in `messages.py`, and tests compare the two.

### `conscience/visual/page/places.js`
Lists every place named in the messages and who named it. A place without a position is listed with the reason and, where there is one, the command that settles it, because leaving it off would look like it was never named. It says "named in", never "lives in", and says so when only one person named a place.

### `conscience/visual/page/places.css`
The look of the places list and its panel, in the page's own colours.

### `conscience/visual/page/globe.js`
The stars behind both views, and the globe: the Earth turning, with a light on each place that has a position. The globe draws to fit whatever box holds it, so there is only ever one, moved and never copied. It is drawn on canvases without a library. The sphere is drawn small, then enlarged and slightly blurred, which is quicker and looks like haze. A place nobody could position gets no light; the list below the headline still names it. Choosing a place turns the globe to it and holds it there. The globe isn't drawn while its view is hidden, but the stars carry on behind the graph. Nothing is drawn while the tab is hidden. `pose()` sets its spin, sinking and fading, and the zoom into the stars, for the flight to the graph. If the Mac asks for less motion the globe holds still, with no shooting stars.

| Threshold | Value | Why |
|---|---|---|
| `ACROSS` | `440` | Pixels across the drawn sphere. Every one is worked out again each frame. |
| `REST_TILT` | `10` | Degrees the north leans toward you, so more of the land shows. |
| `SPIN` | `1.08` | Degrees a second: a full turn takes about five and a half minutes. |
| `TURN` | `1.4` | Seconds to reach a chosen place: long enough to follow, short enough not to wait. |
| `METEOR_EVERY` | `10` | Seconds between shooting stars. The owner's choice. |
| `STARS` | `520` | A full sky that still leaves the words easy to read. |
| `PASSING` | `900` | Stars seen only while zooming. About a third are in view at once, so the sky stays as full as at rest. |
| `OPEN` | `0.7` | How far down its box a chosen place stops, clear of the headline. |
| `OPEN_NARROW` | `0.6` | Higher in a narrow box, where the list below takes more lines. |
| `NARROW` | `1000` | Pixels: a box this wide or less is narrow, as in `globe.css`. |
| `THIN` | `0.7` | A box narrower than this, for its height, shows the globe's whole width. |
| `LOOP` | `8` | Zooming this far into the stars looks the same as not zooming, so a flight can end there without a jump. |
| `NEAR` | `0.05` | A place this close to the globe's edge counts as out of sight. |

### `conscience/visual/page/globe.css`
The opening view's look. The bottom is darkened so the words there stay readable over land.

### `conscience/visual/page/flight.js`
What **Open memory graph** and the name **conscience** in the top bar do. Going out, the words fade, the globe spins up, sinks and fades at the bottom, the stars rush past, and the graph fades in over them. Coming back is the same course flown backwards: the whole graph view fades, then the globe rises and the words return. It only sets the globe's pose, frame by frame, and switches the view.

- It goes by the clock, not by frames, so a slow Mac drops frames but takes no longer.
- Pressing the button again does nothing, and nothing else in the view being left can be pressed on the way. Coming back, neither can the globe's view until the end, because its buttons can't be seen yet. A click or Escape skips to the end; so does any other change of view.
- With reduced motion there is no flight: the other view is simply there. The same goes for anything else that calls `CONSCIENCE_VIEW.go()`.
- Coming back, the globe is left alone until the view changes, because it may be in its frame beside the graph. If a place is chosen, the globe comes round to it before the end.
- However it ends, the globe is left at rest, so the next thing to show it starts from there. While it runs, `<html>` has the class `flying`, and `data-flight` says which way: `out` or `back`.

| Threshold | Value | Why |
|---|---|---|
| `SWITCH`, `LAND` | `1900`, `2500` | Milliseconds until the graph appears, and until it is over. Coming back, the view changes `LAND` - `SWITCH` (600) in. Long enough to follow, short enough not to wait for. Judgement. |
| `SETTLE` | `400` | Milliseconds. A click sooner than this is the second half of a double click, not a skip. |
| `WIND`, `ROUND` | `1500`, `190` | Coming back to a chosen place, the globe is wound this many degrees at this many times its usual speed, while it is too faint to see. Past half way, it comes round to the place in one direction. |

### `conscience/visual/page/flight.css`
How the words and the graph fade, each way. Coming back, the hidden graph has no size until the landing: closing the globe's frame gives it more room, and refitting 250 people then would stop the globe for a fifth of a second as it rises. Its times go with `SWITCH` and `LAND`.

### `conscience/visual/page/resize.js`
The side panel's width: dragged by its left edge, moved with the arrow keys, and reset by a double-click. It is remembered in the browser where a page opened from disk may do that; only the number is kept. The panel gives way when the globe opens beside the graph or the window shrinks, and goes back to the width that was chosen when there is room. The graph refits by itself, in `app.js`.

| Threshold | Value | Why |
|---|---|---|
| `MIN` | `280` | Pixels. Narrower, and a week's bar is too thin to see. |
| `MAX` | `720` | Pixels. Wider, and its lines are too long to read easily. |
| `USUAL` | `400` | Pixels. The width it had before it could be changed. |
| `GRAPH` | `320` | Pixels always left for the graph. With the globe open, all three fit from about 1100. |
| `STEP` | `24` | Pixels for each press of an arrow key. |

### `conscience/visual/page/resize.css`
The handle on the side panel's edge. There is none in a narrow window, where the panel is under the graph.

### `conscience/visual/page/dock.js`
The globe beside the graph, opened and closed with the globe icon above the play button. The page's one globe and its places move into a tall frame, and go back when it closes or you return to the opening view. While it is closed the globe isn't drawn. The icon waits for the flight to end, and is hidden with the timeline while Messages is open.

### `conscience/visual/page/dock.css`
The look of that frame and of the icon that opens it. The frame is 9:16 like a phone, and at most 440 pixels across with its margins. It is never narrower than 280 pixels where there is room, so in a short window it can be wider than 9:16.

| Window | What is open together |
|---|---|
| 904 pixels wide or more | The globe, the graph and the details, side by side. The globe leaves 320 pixels for the graph and 280 for the details. |
| 624 to 903 | The globe beside the graph, or the details. Choosing someone closes the globe; opening the globe again hides the details until it closes. |
| 623 or less | The same turns, with the globe above the graph instead: half the height each, and the places to the left of the globe. |

### `conscience/visual/page/earth.js`
The picture of the Earth, kept as text inside a script. A page opened from disk may not read the pixels of an image file, and the page's policy stays as strict as before. It is NASA Visible Earth's `land_shallow_topo_2048.jpg`, which NASA allows anyone to use, reduced to 1024×512 and saved as a JPEG at quality 75.

### `conscience/visual/page/style.css`
The page's look. It is always dark, whatever the system's theme, because both views sit on the night sky. The graph view has three columns: the globe (once opened), the graph and the panel (once someone is chosen). The name in the top bar is a button that looks like a heading. It and the globe icon show what they do in a small label, on hover and on keyboard focus. No web fonts, since nothing is fetched.

## Made-up data

Nobody's real messages are used here. Phone numbers come from ranges reserved for fiction.

### `conscience/demo/history.py`
Three years of texts with six invented people, each written to have a known shape, plus the problems real data has: both date formats, hidden text, reactions, a second address for one person. It is the same every time, so tests can check exact counts. It refuses to write into a real data folder.

### `conscience/demo/variety.py`
Histories built from settings, for what one history can't show: hundreds of thousands of messages, no Contacts, other scripts, an old Mac.

### `conscience/demo/planted.py`
14 true sentences and 39 false ones about the demo, each false one wrong in a named way. The owner's labels held no false sentences, so they can't show whether the checker would catch one. These can.

| Threshold | Value | Why |
|---|---|---|
| `SIMILARITY_CUT` | `0.45` | For comparison only: halfway between the old cuts of 0.30 and 0.60, kept so results stay comparable. |

### `conscience/demo/chatdb.py`
Writes a Messages database with the real layout.

### `conscience/demo/contactsdb.py`
Writes a Contacts database with the real layout.

### `conscience/demo/blobs.py`
Writes Apple's binary text format, matching the real bytes. The fixed parts hold only Apple's class names.

## Scripts

### `scripts/snapshot.sh`
Copies Messages and Contacts. Recent messages can sit in a separate log file, so both are copied, again if either changed meanwhile, then combined. The old copy is only removed once the new one is in place.

### `scripts/fetch_model.py`
Downloads the embedding model, checked against pinned hashes. It uses `curl` because some Python installs on macOS have no certificates.

### `scripts/fetch_places.py`
Downloads the place list the same way. Everyone gets the same whole file, so the request says nothing about anyone's messages.

### `scripts/build_places.py`
Cuts GeoNames' public files down to the place list. Only needed to publish a new one: it downloads 630 MB, and GeoNames changes daily, so a new build has a new hash.

- Cities come from GeoNames' list of those over 15,000 people. Countries and regions come from its own lists of each, but those have no coordinates, so their positions are taken from the full dump. The build stops if any country or region has none.
- A smaller town is added when a listed place goes by its name and isn't far larger. Without it that place looks like the only one the name can mean: "Truro" was placed in England, never Nova Scotia. This adds 5,068, towns. Before it, 1,471 city names were placed with certainty although a comparable town had been left out; now none are.
- That comparison is with the city of the name if there is one, else the region or country. So Cañada, a Mexican town of 1,183, isn't added and doesn't put Canada in doubt.
- Countries and regions go by their everyday names. The dump says "Republic of Singapore", which is kept as another name.
- Rows whose name is an editor's note with a link in it are left out, and counted.
- Links, postcodes, airport codes and names marked historic are left out, because they make real names match the wrong place. So "Bombay" isn't found.
- The same source files always give the same bytes, so the hash can be checked by anyone who has them.

| Threshold | Value | Why |
|---|---|---|
| `MIN_ALTERNATE` | `3` | Shorter other names in plain letters are codes, such as "ON" and "IN", that are also everyday words. The few people use are in `locate.py`. |
| `RIVAL` | `10` | A town is added if the place sharing its name is at most this many times larger. Judgement, the same factor as `MUCH_LARGER`. |
| `MIN_RIVAL` | `1_000` | People. Judgement: a smaller place could still be meant, and would be missed. |

### `scripts/netlog.py`
Watches a run from outside with macOS's own tools, since the network guard can't see native libraries. If the recording itself didn't work, the result is "inconclusive", never "pass". `--control` makes one deliberate outside attempt, to prove it would be seen.

| Threshold | Value | Why |
|---|---|---|
| `STARTUP` | `1.5` | Seconds for the first sample, before the run starts. |
| `SETTLE` | `2.5` | Seconds for the last sample to land. |
| `MIN_SAMPLES` | `2` | Fewer can't show it was watching throughout. |
| `GRACE` | `5.0` | Seconds a cancelled command gets to stop by itself. |

### `scripts/offline_demo.sh`
The demo with wifi off, for recording. It stops if the Mac is online, so a recording can't be of an online run.

### `scripts/demo.py`
Builds the demo and runs every step. `--require-model` fails if the model isn't ready, so nothing is quietly skipped.

### `scripts/variety.py`
Runs every step that needs no model on the varied histories, recording time and memory.

### `scripts/planted.py`
Scores the checker on the planted sentences.

### `scripts/judge_trial.py`
Runs `ground/trial.py`'s comparisons. Counts only.

### `scripts/review_run.py`
Writes everything the models were asked and answered to one private file. The judge's answers stay hidden until labelling is finished.

### `scripts/messages.py`
Prints one person's messages, filtered by the rules in `conscience/messages.py`.

### `scripts/unread.sh`
Lists unread messages from the copy, so nothing is marked read and no receipt is sent.

### `scripts/bench_scaling.py`
Times the retrieval and graph code against the older versions, and first checks that both give the same result. Results are in [scaling.md](scaling.md).

### `scripts/bench_shape.py`
The same, for shapes.
