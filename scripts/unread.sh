#!/usr/bin/env bash
# Lists unread messages from the snapshot, so they stay unread and no read receipt is sent.
# Shows message text: run it in your own terminal.
#   --no-snapshot   use the last snapshot instead of taking a new one
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DATA_DIR="${CONSCIENCE_DATA_DIR:-$HOME/Library/Application Support/conscience}"
CHAT_DB="$DATA_DIR/snapshots/chat.db"
MEMORY_DB="$DATA_DIR/memory.db"

if [[ "${1:-}" != "--no-snapshot" ]]; then
  "$ROOT/scripts/snapshot.sh" >/dev/null
fi
[[ -r "$CHAT_DB" ]] || { echo "unread: no snapshot yet — run ./scripts/snapshot.sh" >&2; exit 1; }

# Names come from memory.db after `conscience resolve`; before that, handles are shown.
names="SELECT NULL AS raw, NULL AS name WHERE 0"
attach=""
resolved=0
if [[ -r "$MEMORY_DB" ]]; then
  # The path goes to sqlite3 as an argument here, never into SQL text.
  resolved="$(sqlite3 -readonly "$MEMORY_DB" "SELECT count(*) FROM sqlite_master
    WHERE type = 'table' AND name IN ('handles', 'handle_keys', 'person_handles', 'persons');" \
    2>/dev/null || echo 0)"
fi
if [[ "$resolved" == "4" ]]; then
  # Inside the SQL string literal ATTACH needs, a ' in the path is doubled.
  quote="'"
  attach="ATTACH '${MEMORY_DB//$quote/$quote$quote}' AS mem;"
  names="SELECT h.raw, p.name FROM mem.handles h
         JOIN mem.handle_keys k ON k.handle_id = h.id
         JOIN mem.person_handles ph ON ph.key = k.key
         JOIN mem.persons p ON p.id = ph.person_id
         WHERE p.name IS NOT NULL"
fi

# -readonly covers the attached memory.db too. Dates are seconds in old rows, nanoseconds in new
# ones: convert before sorting.
secs="(CASE WHEN m.date > 100000000000 THEN m.date / 1000000000 ELSE m.date END)"
list() {   # $1: the ATTACH statement, or nothing; $2: the query naming senders
  sqlite3 -readonly -header -column "$CHAT_DB" "
$1
WITH names AS ($2)
SELECT datetime($secs + 978307200, 'unixepoch', 'localtime') AS at,
       coalesce((SELECT name FROM names WHERE raw = h.id LIMIT 1), h.id, '?') AS sender,
       coalesce(c.display_name, CASE WHEN m.cache_roomnames IS NULL THEN 'direct' ELSE 'group' END)
         AS chat,
       coalesce(nullif(m.text, ''), '[attachment or rich text]') AS text
FROM message m
LEFT JOIN handle h ON h.ROWID = m.handle_id
LEFT JOIN chat_message_join cmj ON cmj.message_id = m.ROWID
LEFT JOIN chat c ON c.ROWID = cmj.chat_id AND c.display_name <> ''
WHERE m.is_from_me = 0 AND m.is_read = 0
  AND m.associated_message_type = 0 AND m.item_type = 0
GROUP BY m.ROWID
ORDER BY $secs, m.ROWID;"
}
# `ingest` can remove the name tables mid-run: then list by handle. Captured first, so a failed
# try prints nothing.
if ! out="$(list "$attach" "$names" 2>/dev/null)"; then
  out="$(list "" "SELECT NULL AS raw, NULL AS name WHERE 0")"
fi
printf '%s\n' "$out"

count="$(sqlite3 -readonly "$CHAT_DB" "SELECT count(*) FROM message WHERE is_from_me = 0
  AND is_read = 0 AND associated_message_type = 0 AND item_type = 0;")"
taken="$(sed -n 's/.*"created_at": *"\([^"]*\)".*/\1/p' "$DATA_DIR/snapshots/manifest.json" 2>/dev/null | head -1)"
echo
echo "$count unread, as of the snapshot taken ${taken:-at an unknown time}."
