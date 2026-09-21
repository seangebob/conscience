a system that reads message histories that can turn into:
- a graph of people, places, reccuring events
- narrated summary of relationships and life patterns
    - every sentence is points back to the exact message that justify it.

nothing leaves the machine.
## Setup

Requires macOS, [uv](https://docs.astral.sh/uv/), and the `sqlite3` CLI (preinstalled).

1. Install and check your machine:
   ```sh
   uv sync
   uv run python -m memgraph doctor
   ```
   `doctor` names the app that needs Full Disk Access, tells you what is still missing, and exits non-zero until the pipeline can run.
2. **Grant Full Disk Access** to the app `doctor` names (System Settings → Privacy & Security → Full Disk Access, or `uv run python -m memgraph doctor --open-settings`), then **quit and reopen that app** — the grant does not apply to already-running processes. macOS blocks `~/Library/Messages` and the Contacts databases without it.
3. Snapshot your data:
   ```sh
   ./scripts/snapshot.sh
   ```
   This copies `chat.db` and your Contacts databases into `~/Library/Application Support/memgraph/snapshots/` as read-only, self-contained files, with a `manifest.json` recording row counts and source timestamps. The pipeline only ever reads these copies. Re-run it whenever you want fresh data — `doctor` tells you when the live data has moved on.
4. Build the message table (M1):
   ```sh
   uv run python -m memgraph ingest
   ```
   Reads the snapshot into `memory.db`: text recovered (including from `attributedBody`), timestamps converted, every message tagged direct or group. Prints counts only, never message text.

   Message sources sit behind one interface (`memgraph/sources/base.py`), and identity is `(source, source_id)`. iMessage on macOS is the only reader today; an iPhone backup, WhatsApp export or Signal database would be another file in `memgraph/sources/`, with nothing downstream changing.
5. Normalize handles (M2.1):
   ```sh
   uv run python -m memgraph resolve
   ```
   Runs all of M2: normalizes handles, reads Contacts, builds people, and proposes merges for handles Contacts cannot link. Counts only, no names.

   Then review what it could not decide — these show your handles and contact names, so run them yourself:
   ```sh
   uv run python -m memgraph suggestions   # merge candidates, with the evidence for each
   uv run python -m memgraph people        # who you talk to, most messages first
   ```
   Confirm a merge (or name someone, or mark a handle as a service) in `~/Library/Application Support/memgraph/overrides.toml`, then re-run `resolve`. Nothing is ever merged on a guess.

   Check the result at any time:
   ```sh
   uv run python -m memgraph verify
   ```
   Invariants (every handle maps to one person, every message attributed, you are one person) fail the run; judgement calls are listed as reviews. Counts only, no names.

   `memgraph doctor` additionally fails if `memory.db` was built from an older snapshot than the one on disk — otherwise every later number would quietly describe stale data.
6. Verify timestamps against the Messages app:
   ```sh
   uv run python -m memgraph spot-check
   ```
   Prints 10 messages spread across years, **including their text** — run it in your own terminal.
7. Run the tests: `uv run pytest`

Personal data lives in `~/Library/Application Support/memgraph/` (override with `MEMGRAPH_DATA_DIR`), outside the repo and outside any cloud-synced folder. `data/` stays gitignored as a backstop.

## Privacy guarantees

- `memgraph.netguard.install()` makes any connection, datagram, or DNS lookup to a non-loopback address raise. Loopback stays open for the local model server. Every test runs under it. It covers Python sockets only, so the full pipeline is also verified with wifi off.
- `tests/test_dependencies.py` fails if a cloud or telemetry SDK enters `uv.lock`.
- Snapshots are opened with SQLite's read-only mode, and the files themselves are write-protected.
- The snapshot script and `memory.db` refuse to write into cloud-synced folders — iCloud Drive (including Desktop & Documents sync), Dropbox, Google Drive, OneDrive — so message history can't be uploaded by a sync client. Symlinks are resolved before checking.
