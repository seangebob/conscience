#!/usr/bin/env bash
# Snapshot iMessage + Contacts databases into data/snapshots/ (read-only copies).
#
# Every later stage reads these copies, never the live files. The live DBs run
# in WAL mode, so recent messages may sit in chat.db-wal rather than chat.db;
# we copy all three files, then use SQLite's backup API to fold them into one
# self-contained file.
#
# Requires Full Disk Access for the terminal/IDE running this script.
# Source paths can be overridden (used by tests):
#   MEMGRAPH_MESSAGES_DIR, MEMGRAPH_ADDRESSBOOK_DIR, MEMGRAPH_DATA_DIR
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MESSAGES_DIR="${MEMGRAPH_MESSAGES_DIR:-$HOME/Library/Messages}"
ADDRESSBOOK_DIR="${MEMGRAPH_ADDRESSBOOK_DIR:-$HOME/Library/Application Support/AddressBook}"
DATA_DIR="${MEMGRAPH_DATA_DIR:-$ROOT/data}"
DEST="$DATA_DIR/snapshots"

die() { echo "snapshot: $*" >&2; exit 1; }

command -v sqlite3 >/dev/null || die "sqlite3 not found"
[[ -r "$MESSAGES_DIR/chat.db" ]] || die "cannot read $MESSAGES_DIR/chat.db
  Grant Full Disk Access to your terminal/IDE:
  System Settings > Privacy & Security > Full Disk Access"

mkdir -p "$DATA_DIR"
STAGE="$(mktemp -d "$DATA_DIR/.snapshot.XXXXXX")"
trap 'chmod -R u+w "$STAGE" 2>/dev/null; rm -rf "$STAGE"' EXIT
mkdir -p "$STAGE/out/contacts" "$STAGE/raw"

# Copy a live db (+ WAL sidecars) to the raw area, then consolidate into $2.
consolidate() {
  local src="$1" out="$2" raw
  raw="$STAGE/raw/$(basename "$out")"
  cp "$src" "$raw"
  for ext in -wal -shm; do
    [[ -e "$src$ext" ]] && cp "$src$ext" "$raw$ext"
  done
  sqlite3 "$raw" ".backup '$out'"
  # The backup inherits WAL mode; switch to a plain single-file journal so
  # read-only opens never need to create -wal/-shm sidecars.
  sqlite3 "$out" 'PRAGMA journal_mode=DELETE;' >/dev/null
  # Apple's sqlite3 can leave a stale -shm behind; the db is closed and no
  # longer in WAL mode, so the sidecars are safe to drop.
  rm -f "$out-wal" "$out-shm"
  [[ "$(sqlite3 "$out" 'PRAGMA integrity_check;')" == "ok" ]] \
    || die "integrity check failed for $src"
}

consolidate "$MESSAGES_DIR/chat.db" "$STAGE/out/chat.db"

# Contacts: one DB per account under Sources/<UUID>/, plus a top-level one.
contacts=0
if [[ -r "$ADDRESSBOOK_DIR" ]]; then
  if [[ -f "$ADDRESSBOOK_DIR/AddressBook-v22.abcddb" ]]; then
    consolidate "$ADDRESSBOOK_DIR/AddressBook-v22.abcddb" "$STAGE/out/contacts/main.abcddb"
    contacts=$((contacts + 1))
  fi
  for db in "$ADDRESSBOOK_DIR"/Sources/*/AddressBook-v22.abcddb; do
    [[ -f "$db" ]] || continue
    uuid="$(basename "$(dirname "$db")")"
    consolidate "$db" "$STAGE/out/contacts/$uuid.abcddb"
    contacts=$((contacts + 1))
  done
fi
[[ $contacts -gt 0 ]] || echo "snapshot: warning: no Contacts databases found (M2 will have no names)" >&2

messages="$(sqlite3 "$STAGE/out/chat.db" 'SELECT count(*) FROM message;')"
source_mtime="$(date -u -r "$(stat -f %m "$MESSAGES_DIR/chat.db")" +%Y-%m-%dT%H:%M:%SZ)"
wal_mtime=""
[[ -e "$MESSAGES_DIR/chat.db-wal" ]] && \
  wal_mtime="$(date -u -r "$(stat -f %m "$MESSAGES_DIR/chat.db-wal")" +%Y-%m-%dT%H:%M:%SZ)"

cat > "$STAGE/out/manifest.json" <<JSON
{
  "created_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "chat_db": {
    "source": "$MESSAGES_DIR/chat.db",
    "source_mtime": "$source_mtime",
    "source_wal_mtime": "$wal_mtime",
    "message_rows": $messages,
    "sha256": "$(shasum -a 256 "$STAGE/out/chat.db" | cut -d' ' -f1)"
  },
  "contacts_dbs": $contacts
}
JSON

chmod -R a-w "$STAGE/out"
chmod u+w "$STAGE/out"  # directory stays writable so the next run can replace it

# Swap in atomically-ish: old snapshot is only removed once the new one is complete.
if [[ -d "$DEST" ]]; then
  chmod -R u+w "$DEST"
  mv "$DEST" "$STAGE/old"
fi
mv "$STAGE/out" "$DEST"

echo "snapshot: $messages messages, $contacts contacts DB(s) -> $DEST"
