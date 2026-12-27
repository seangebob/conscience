# Testing

```sh
uv run pytest -m quick    # 126 tests, about 7 seconds: every stage and every privacy guarantee
uv run pytest             # the full suite, about 2 and a half minutes
```
The quick set needs neither model. Running fewer tests changes nothing about how conscience runs; the full set is what catches a regression.

Every test runs with outbound networking blocked, and none reads your real data folder: `tests/conftest.py` points the suite at an empty temporary one before anything loads. `tests/test_demo.py` runs the whole pipeline on the demo history, where every relationship is written to have a known shape and both of the real chat.db's encoding quirks are present. Nothing runs the tests automatically; run them yourself before trusting a change.

`tests/test_visual_browser.py` opens the page in headless Chrome. Chrome gets an empty profile and can't look up any address, so nothing gets out. It sees what the other page tests can't: whether the globe is drawn, whether each place is where it should be and can be reached in a wide and a narrow window, and whether the page asks for anything. It is skipped where Chrome isn't installed. `test_visual_flight.py`, `test_visual_panel.py` and `test_visual_dock.py` check the flight, the side panel and the globe beside the graph the same way, and `test_visual_scene.py` goes through all of them in one visit.

## Other histories

The tests and the demo use made-up data, and the only real history conscience has run on is its author's: about 19,000 messages, one country, all from a recent Mac. Two scripts reach further.

**Made-up histories of other shapes.** [`scripts/variety.py`](../scripts/variety.py) writes histories from a handful of settings ([`conscience/demo/variety.py`](../conscience/demo/variety.py)) and runs every step that needs no model on each one, recording each step's time and peak memory:

| Profile | What it has that the author's history doesn't |
|---|---|
| typical | 50,000 messages, 120 people, 15 groups, 6 years |
| large | 300,000 messages, 400 people, groups of up to 25, 10 years |
| old-mac | 12 years, everything before 2020 dated in seconds (older macOS) |
| all-seconds | every date in seconds |
| no-contacts | no Contacts database at all |
| many-sources | three Contacts databases, most people in more than one |
| unlinked | a fifth of direct messages missing their chat |
| international | UK numbers and text in a dozen scripts, emoji-only messages |
| groups-only | no one-on-one chats |
| tiny, empty | almost nothing, and nothing |

```sh
uv run python scripts/variety.py --small    # every profile at a tenth of its size: about a minute
uv run python scripts/variety.py            # full size: several minutes, most of it the 300,000-message one
```

Everyone in them is made up: numbers are from ranges kept for fiction, emails are at example.com. Each run writes into a new temporary folder unless you pass `--dir PATH`. A profile's folder there is rebuilt each run, so the script refuses your real data folder, and any profile folder that holds files it didn't make, before writing anything.

**Your own history.** `conscience report` prints a report you can share: your Mac's chip, memory and macOS version, each step's result, totals (messages, people, places, shapes, summaries), and what `doctor` and `verify` found. It prints no name, handle, place or message text. [testers.md](testers.md) is the guide to give someone who is trying conscience for you.

```sh
uv run python -m conscience report                # runs only what is missing or didn't finish
uv run python -m conscience report --rebuild      # runs every step again, to time them: clears the summaries
uv run python -m conscience report --with-model   # writes and checks the summaries too
```

| Result | Meaning |
|---|---|
| `current` | Built, and nothing it was built from has changed. Not run. |
| `out of date` | Built, but something under it changed, or a step under it is out of date or just failed. Not run: rebuilding would clear the summaries. `conscience start` rebuilds it. For `visual`, the page no longer matches the database, or one of its files is missing, damaged or from another export. |
| `not built` | Never run. By default this is only `narrate` and `ground`, which need `--with-model` and nothing under them out of date, or a step after one that failed. |
| `not finished` | Started before and failed or was stopped, and not run this time, for the same two reasons. |
| `passed`, `failed` | Run just now, with its time and peak memory. |

If a step fails, the report gives only the kind of error and where in the code it happened, never the error's message, which can quote a handle. The full log is saved in your data folder as `report-STEP.log`, readable only by you, and deleted when a later report finds the step passing. If the data folder is in a cloud-synced folder, no step runs and no log is saved. If a detail holds a word that is also a name, handle or place in your data, it is replaced by a note saying so. Read the report before sending it anyway.

The command exits 1 if a step, a `doctor` check or a `verify` check failed, or if there is no copy of the messages yet. Warnings, reviews and steps out of date don't change that.

Labels survive `--rebuild`; summaries don't. Add `--with-model` to write them again in the same run. On its own, `--with-model` never summarizes out-of-date data: it leaves both steps out and says to run `conscience start` first.
