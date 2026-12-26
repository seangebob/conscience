# conscience

A tool that builds a graph of the people and places in your messages, tracks how each relationship changed over time, and uses a local LLM to write short summaries, where every sentence points back to the messages behind it. Nothing leaves your machine.

## Requirements

- **A Mac with Apple Silicon (M1 or later), on macOS 14 Sonoma or later.** Intel Macs are not supported: ONNX Runtime, which runs the embedding model, publishes no Intel macOS build, so `uv sync` fails there.
- **[uv](https://docs.astral.sh/uv/).** It installs Python 3.13 itself if you don't have it. The `sqlite3` command-line tool is also needed, and macOS ships it.
- **Disk:** about 400 MB for the Python environment and the embedding model, plus your data folder (72 MB for about 19,000 messages on the Mac it was built on).
- **Memory:** every step except narration is light; the demo peaks at about 270 MB.
- **For narration** (`narrate` and `ground`, optional): [Ollama](https://ollama.com) and the Qwen3.5 9B model, a 7.6 GB download. Plan on 16 GB of RAM. It was built and measured on a 16 GB Mac, where 25 relationships took about 3.5 minutes; 8 GB has not been tried and is likely too little. Without the model, every other step still runs.
- **Full Disk Access** for the app you run it from, so it can copy your messages ([setup step 2](docs/setup.md)). The demo doesn't need it.

It has only been run on one person's real message history so far, so expect rough edges on yours.

## Try it without your data

```sh
uv sync                                # once: downloads the dependencies
uv run python scripts/fetch_model.py   # once: downloads the small embedding model
uv run python scripts/fetch_places.py  # once: downloads the list of the world's places
export UV_OFFLINE=1                    # from here on, uv makes no connections either
uv run python scripts/demo.py
```

This builds three years of made-up texts with six people who don't exist and runs every step on them, in a folder of its own (`~/Library/Application Support/conscience-demo`). Everything it prints is about made-up people. With the local model running ([setup step 9](docs/setup.md)) it also narrates and checks them; without it, those two steps are skipped.

## Run it on your messages

```sh
uv sync                                 # once: downloads the dependencies
uv run python scripts/fetch_model.py    # once: downloads the embedding model
uv run python scripts/fetch_places.py   # once: downloads the list of the world's places
export UV_OFFLINE=1                     # from here on, uv makes no connections either
uv run python -m conscience start       # access, a copy of your messages, every step, the page
```

The first time, `start` opens System Settings at Full Disk Access and stops: macOS has no way for an app to ask for it. Switch on the app it names, choose Quit & Reopen, and run `start` again. From then on it copies your messages and contacts (read-only), builds each step, writes the summaries if the local model is running (setup step 9), and opens the page. If it stops, it says why and what to do ([docs/troubleshooting.md](docs/troubleshooting.md)). Run again, it rebuilds only what is out of date; `--refresh` takes a new copy of your messages first, `--no-narrate` leaves the summaries out.

`uv run python -m conscience report` prints a report you can share if you're testing conscience or need help: counts and check results, with no names, numbers or messages ([docs/testers.md](docs/testers.md)).

The steps `start` runs, one at a time, as [docs/setup.md](docs/setup.md) describes them:

```sh
uv run python -m conscience doctor      # names the app that needs Full Disk Access
./scripts/snapshot.sh                   # read-only copy of your messages and contacts
uv run python -m conscience ingest      # messages
uv run python -m conscience resolve     # who is who
uv run python -m conscience graph       # people, places and who talks to whom
uv run python -m conscience shape       # how each relationship changed over time
uv run python -m conscience retrieve    # the moments worth narrating
uv run python -m conscience narrate     # needs the local model, a separate download (setup step 9)
uv run python -m conscience ground      # checks each sentence against what it cites
uv run python -m conscience visual --open
uv run python -m conscience visual --messages --open   # also every message, to search and read (opt-in)
```

Set `UV_OFFLINE=1` in every terminal you run conscience from, or add `--offline` after `uv run`. Without it, `uv run` can re-check one dependency's download with GitHub before it starts. That's uv checking its install, not conscience, but it is still a connection.

Each step prints counts only. The commands that show names or message text are separate, and meant for your own terminal. [docs/setup.md](docs/setup.md) walks through every step: granting Full Disk Access, merging people Contacts can't link, running the model with its cloud features off, and labelling sentences to check the checker.

Your data stays in `~/Library/Application Support/conscience/`, outside the repo and outside any cloud-synced folder.

## Does it make things up?

On the owner's history in November 2026, 0 of 129 narrated sentences were not shown by the messages they cite (95% interval 0–3%). The owner judged each by hand, and re-read the 7 first marked "not shown" before accepting them.

A rebuild in December gave 0 of 134, but that result is weaker: the first pass labelled 139 sentences in 32 seconds, too fast to have read them, and the review tool didn't record whether the owner re-read the 134 they kept.

The automatic checker catches 36 of 39 planted false sentences on made-up data, but disagrees too often with the owner's labels to be trusted on real sentences, and says so. Method, numbers and limits: [docs/results.md](docs/results.md).

## Privacy

Nothing leaves your machine. Setup downloads the dependencies, two models and a list of the world's places once; after that, with `UV_OFFLINE=1`, nothing connects anywhere but this Mac. Every step runs under a network guard that blocks connections to anything but this Mac, and `scripts/netlog.py` checks a run from the operating system's side. That check found ONNX Runtime sending telemetry to Microsoft (now switched off) and Ollama reaching ollama.com (avoided by how setup starts it). Details: [docs/privacy.md](docs/privacy.md).

## Docs

- [setup.md](docs/setup.md): every step on your own messages, in full
- [troubleshooting.md](docs/troubleshooting.md): every message `start` and `doctor` can give, and what to do
- [testers.md](docs/testers.md): trying it for someone else, and the counts-only report to send them
- [results.md](docs/results.md): does the narrator make things up, measured
- [privacy.md](docs/privacy.md): how "nothing leaves your machine" is enforced and checked
- [engineering.md](docs/engineering.md): the hard parts of reading Apple's message database
- [testing.md](docs/testing.md): running the tests
- [architecture.md](docs/architecture.md) and [structure.md](docs/structure.md): how it fits together, and where each file lives
- [design.md](docs/design.md): what each file does, its design choices, and the reason for each threshold
- [milestone.md](docs/milestone.md): progress, measurements and the reasoning behind each decision
- [next-steps.md](docs/next-steps.md): what is missing today, and the plan for it

## License

MIT. See [LICENSE](LICENSE).

The place list is cut down from [GeoNames](https://www.geonames.org/), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). `scripts/build_places.py` shows exactly what was changed.
