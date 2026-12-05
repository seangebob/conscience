# Testing

```sh
uv run pytest -m quick    # 106 tests, about 7 seconds: every stage and every privacy guarantee
uv run pytest             # the full suite, about 2 minutes
```
The quick set needs neither model. Running fewer tests changes nothing about how conscience runs; the full set is what catches a regression.

Every test runs with outbound networking blocked, and none reads your real data folder: `tests/conftest.py` points the suite at an empty temporary one before anything loads. `tests/test_demo.py` runs the whole pipeline on the demo history, where every relationship is written to have a known shape and both of the real chat.db's encoding quirks are present. Nothing runs the tests automatically; run them yourself before trusting a change.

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
uv run python scripts/variety.py            # full size: about 10 minutes, most of it the 300,000-message one
```

Everyone in them is made up: numbers are from ranges kept for fiction, emails are at example.com. Each run writes into a new temporary folder unless you pass `--dir PATH`. A profile's folder there is rebuilt each run, so the script refuses your real data folder, and any profile folder that holds files it didn't make, before writing anything.

**Your own history.** If you try conscience on your messages, [`scripts/field_report.py`](../scripts/field_report.py) runs the same steps on your snapshot and prints a report you can share: your Mac's chip, memory and macOS version, each step's result, time and peak memory, and totals (messages, people, edges, shapes, windows). It prints no name, handle, place or message text, and writes your home folder as `~`. If a step fails, the report gives only the kind of error and where in the code it happened, never the error's message, which can quote a handle. The full log is saved in your data folder as `field-report-STEP.log`, readable only by you. Read the report before sending it anyway.

```sh
./scripts/snapshot.sh                                  # if you haven't yet
uv run python scripts/field_report.py                  # every step that needs no model
uv run python scripts/field_report.py --with-model     # narrate and ground too
```

Like running the steps yourself, it rebuilds `memory.db` from the snapshot. Your labels survive; earlier narrations don't. `--with-model` writes them again; without it, run `narrate` afterwards if you want them back.
