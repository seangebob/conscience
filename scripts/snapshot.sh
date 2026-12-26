#!/usr/bin/env bash
# Copies the iMessage and Contacts databases, read-only, into <data dir>/snapshots/.
# Needs Full Disk Access. The data dir must not be in a cloud-synced folder.
# Paths can be set with CONSCIENCE_MESSAGES_DIR, CONSCIENCE_ADDRESSBOOK_DIR, CONSCIENCE_DATA_DIR.
set -euo pipefail
umask 077

MESSAGES_DIR="${CONSCIENCE_MESSAGES_DIR:-$HOME/Library/Messages}"
ADDRESSBOOK_DIR="${CONSCIENCE_ADDRESSBOOK_DIR:-$HOME/Library/Application Support/AddressBook}"
DATA_DIR="${CONSCIENCE_DATA_DIR:-$HOME/Library/Application Support/conscience}"
[[ "$DATA_DIR" == /* ]] || DATA_DIR="$PWD/$DATA_DIR"
DEST="$DATA_DIR/snapshots"

die() { echo "snapshot: $*" >&2; exit 1; }

command -v sqlite3 >/dev/null || die "sqlite3 not found"
[[ -r "$MESSAGES_DIR/chat.db" ]] || die "cannot read $MESSAGES_DIR/chat.db
  Grant Full Disk Access to your terminal/IDE:
  System Settings > Privacy & Security > Full Disk Access"

# Refuse cloud-synced folders, or the whole history would be uploaded. Mirrors db.synced_location.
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
  Set CONSCIENCE_DATA_DIR to a local path, e.g. ~/Library/Application Support/conscience"
fi

mkdir -p "$DATA_DIR"
chmod 700 "$DATA_DIR"
STAGE="$(mktemp -d "$DATA_DIR/.snapshot.XXXXXX")"
# On any exit, put back a last snapshot that was moved aside but not replaced.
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

# Copy a live db and its -wal, then consolidate into $2. Retry until neither changed during the
# copy: SQLite silently ignores a WAL that doesn't match.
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
  # Only the basename goes inside the quotes, so a ' in the path can't break it.
  (cd "$(dirname "$out")" && sqlite3 "$raw" ".backup '$(basename "$out")'")
  # Leave WAL mode, so read-only opens never need -wal/-shm files.
  sqlite3 "$out" 'PRAGMA journal_mode=DELETE;' >/dev/null
  # Safe to drop: the db is closed and no longer in WAL mode.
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

# Swap in. The old snapshot goes only once the new one is in place, and comes back if that fails.
if [[ -d "$DEST" ]]; then
  mv "$DEST" "$STAGE/old"
fi
if ! mv "$STAGE/out" "$DEST"; then
  if [[ -d "$STAGE/old" ]]; then mv "$STAGE/old" "$DEST"; fi
  die "could not install new snapshot; previous snapshot kept"
fi

echo "snapshot: $messages messages, $contacts contacts DB(s) -> $DEST"
