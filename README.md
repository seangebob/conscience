a system that reads message histories that can turn into:
- a graph of people, places, reccuring events
- narrated summary of relationships and life patterns
    - every sentence is points back to the exact message that justify it.

nothing leaves the machine.
## Setup

Requires macOS, [uv](https://docs.astral.sh/uv/), and the `sqlite3` CLI (preinstalled).

1. **Grant Full Disk Access** to your terminal or IDE: System Settings → Privacy & Security → Full Disk Access. macOS blocks reading `~/Library/Messages` and Contacts without it.
2. Install and test:
   ```sh
   uv sync
   uv run pytest
   ```
3. Snapshot your data:
   ```sh
   ./scripts/snapshot.sh
   ```
   This copies `chat.db` and your Contacts databases into `data/snapshots/` as read-only, self-contained files, with a `manifest.json` recording row counts and source timestamps. The pipeline only ever reads these copies. Re-run it whenever you want fresh data.

`data/` is gitignored. Nothing in it should ever be committed.

## Privacy guarantees

- `memgraph.netguard.install()` makes any connection, datagram, or DNS lookup to a non-loopback address raise. Loopback stays open for the local model server. Every test runs under it. It covers Python sockets only, so the full pipeline is also verified with wifi off.
- `tests/test_dependencies.py` fails if a cloud or telemetry SDK enters `uv.lock`.
- Snapshots are opened with SQLite's read-only mode, and the files themselves are write-protected.
