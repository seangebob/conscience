#!/usr/bin/env bash
# Snapshot iMessage + Contacts databases into <data dir>/snapshots/ (read-only
# copies). The data dir defaults to ~/Library/Application Support/memgraph and
# must not be inside a cloud-synced folder.
#
# Every later stage reads these copies, never the live files. The live DBs run
# in WAL mode, so recent messages may sit in chat.db-wal rather than chat.db;
# we copy the db and its -wal, then use SQLite's backup API to fold them into
# one self-contained file. (-shm is not copied: SQLite rebuilds it from the WAL
# when the copy is opened with no other connections.)
#
# Requires Full Disk Access for the terminal/IDE running this script.
# Source paths can be overridden (used by tests):
#   MEMGRAPH_MESSAGES_DIR, MEMGRAPH_ADDRESSBOOK_DIR, MEMGRAPH_DATA_DIR
set -euo pipefail
umask 077

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
MESSAGES_DIR="${MEMGRAPH_MESSAGES_DIR:-$HOME/Library/Messages}"
ADDRESSBOOK_DIR="${MEMGRAPH_ADDRESSBOOK_DIR:-$HOME/Library/Application Support/AddressBook}"
DATA_DIR="${MEMGRAPH_DATA_DIR:-$HOME/Library/Application Support/memgraph}"
[[ "$DATA_DIR" == /* ]] || DATA_DIR="$PWD/$DATA_DIR"
DEST="$DATA_DIR/snapshots"

die() { echo "snapshot: $*" >&2; exit 1; }

command -v sqlite3 >/dev/null || die "sqlite3 not found"
[[ -r "$MESSAGES_DIR/chat.db" ]] || die "cannot read $MESSAGES_DIR/chat.db
  Grant Full Disk Access to your terminal/IDE:
  System Settings > Privacy & Security > Full Disk Access"

# Refuse cloud-synced destinations (iCloud Desktop & Documents, Dropbox, Google
# Drive, OneDrive): a snapshot there would upload the whole message history.
# Mirrors memgraph.db.synced_location; symlinks are resolved first.
synced_ancestor() {
  local p="$1"
  while [[ ! -e "$p" ]]; do p="$(dirname "$p")"; done
  p="$(cd "$p" && pwd -P)"
  case "$p/" in
    *"/Library/Mobile Documents/"*|*"/Library/CloudStorage/"*) echo "$p"; return 0 ;;
  esac
  while :; do
    if xattr -p com.apple.file-provider-domain-id "$p" >/dev/null 2>&1; then
      echo "$p"; return 0
    fi
    [[ "$p" == "/" ]] && return 1
    p="$(dirname "$p")"
  done
}
if synced="$(synced_ancestor "$DATA_DIR")"; then
  die "refusing to write personal data into a cloud-synced folder: $synced
  Data dir: $DATA_DIR
  Set MEMGRAPH_DATA_DIR to a local path, e.g. ~/Library/Application Support/memgraph"
fi

mkdir -p "$DATA_DIR"
chmod 700 "$DATA_DIR"
STAGE="$(mktemp -d "$DATA_DIR/.snapshot.XXXXXX")"
# On any exit: a last snapshot moved aside but not replaced (the run stopped
# between the two moves below) goes back first; then the stage goes.
cleanup() {
  if [[ -d "$STAGE/old" && ! -e "$DEST" ]]; then mv "$STAGE/old" "$DEST"; fi
  chmod -R u+w "$STAGE" 2>/dev/null; rm -rf "$STAGE"
}
trap cleanup EXIT                 # bash runs it on a signal's exit too
mkdir -p "$STAGE/out/contacts" "$STAGE/raw"

# "mtime size" of a file and its -wal; changes if the app writes mid-copy.
fingerprint() {
  stat -f '%Fm %z' "$1"
  if [[ -e "$1-wal" ]]; then stat -f '%Fm %z' "$1-wal"; fi
}

# Copy a live db (+ -wal) to the raw area, then consolidate into $2.
# The db and -wal are two separate copies, so the app can write (or checkpoint)
# between them, producing a pair whose WAL SQLite silently ignores. Retry
# until both files are unchanged across the copy.
consolidate() {
  local src="$1" out="$2" raw before after attempt attempt_mtime attempt_wal_mtime
  raw="$STAGE/raw/$(basename "$out")"
  for attempt in 1 2 3 4 5; do
    rm -f "$raw" "$raw-wal"
    before="$(fingerprint "$src")"
    attempt_mtime="$(mtime_utc "$src")"
    attempt_wal_mtime=""
    if [[ -e "$src-wal" ]]; then attempt_wal_mtime="$(mtime_utc "$src-wal")"; fi
    cp "$src" "$raw"
    if [[ -e "$src-wal" ]]; then cp "$src-wal" "$raw-wal"; fi
    after="$(fingerprint "$src")"
    if [[ "$before" == "$after" ]]; then
      CONSOLIDATED_SOURCE_MTIME="$attempt_mtime"
      CONSOLIDATED_WAL_MTIME="$attempt_wal_mtime"
      break
    fi
    [[ $attempt -lt 5 ]] || die "$src kept changing during copy; quit the app and retry"
    sleep 1
  done
  # Only the fixed basename goes inside the dot-command's quotes, so project
  # paths containing a ' can't break it.
  (cd "$(dirname "$out")" && sqlite3 "$raw" ".backup '$(basename "$out")'")
  # The backup inherits WAL mode; switch to a plain single-file journal so
  # read-only opens never need to create -wal/-shm sidecars.
  sqlite3 "$out" 'PRAGMA journal_mode=DELETE;' >/dev/null
  # Apple's sqlite3 can leave a stale -shm behind; the db is closed and no
  # longer in WAL mode, so the sidecars are safe to drop.
  rm -f "$out-wal" "$out-shm"
  [[ "$(sqlite3 "$out" 'PRAGMA integrity_check;')" == "ok" ]] \
    || die "integrity check failed for $src"
}

# Capture the source mtimes from the same stable attempt that produced the copy.
mtime_utc() { date -u -r "$(stat -f %m "$1")" +%Y-%m-%dT%H:%M:%SZ; }
CONSOLIDATED_SOURCE_MTIME=""
CONSOLIDATED_WAL_MTIME=""
consolidate "$MESSAGES_DIR/chat.db" "$STAGE/out/chat.db"
source_mtime="$CONSOLIDATED_SOURCE_MTIME"
wal_mtime="$CONSOLIDATED_WAL_MTIME"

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
# Escape a string for a JSON string literal (paths may contain " or \).
json_str() { local v="${1//\\/\\\\}"; printf '"%s"' "${v//\"/\\\"}"; }

cat > "$STAGE/out/manifest.json" <<JSON
{
  "created_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "chat_db": {
    "source": $(json_str "$MESSAGES_DIR/chat.db"),
    "source_mtime": "$source_mtime",
    "source_wal_mtime": "$wal_mtime",
    "message_rows": $messages,
    "sha256": "$(shasum -a 256 "$STAGE/out/chat.db" | cut -d' ' -f1)"
  },
  "contacts_dbs": $contacts
}
JSON

chmod -R go-rwx "$STAGE/out"
chmod -R a-w "$STAGE/out"
chmod u+w "$STAGE/out"  # directory stays writable so the next run can replace it

# Swap in: the old snapshot is only discarded once the new one is in place,
# and is put back if the swap fails, as it was: moving a directory needs no
# write permission on what it holds, so its read-only files stay read-only.
if [[ -d "$DEST" ]]; then
  mv "$DEST" "$STAGE/old"
fi
if ! mv "$STAGE/out" "$DEST"; then
  if [[ -d "$STAGE/old" ]]; then mv "$STAGE/old" "$DEST"; fi
  die "could not install new snapshot; previous snapshot kept"
fi

echo "snapshot: $messages messages, $contacts contacts DB(s) -> $DEST"
