"""iMessage on macOS: read a chat.db snapshot into canonical records.

Everything Apple-specific lives here (see "Real-data profile" in docs/milestone.md):
- Tapbacks (associated_message_type != 0) and system items (item_type != 0)
  are not messages; they are counted, not emitted.
- Dates are seconds since 2001-01-01 in old rows, nanoseconds in new ones.
- Text comes from `text`, falling back to decoding `attributedBody`.
- Some messages lose their chat_message_join row. cache_roomnames is set on
  every group message and on no direct one, so an unlinked message without it
  was direct; its chat is inferred from the sender when that is unambiguous.
- chat_handle_join lists only *current* members. Anyone who posted and later
  left is reported as a former member, so group participation stays complete.
- One chat_identifier can name several chats (the same group over iMessage and
  SMS). An unlinked message's room is the one chat with its identifier on the
  message's own transport. A message on another transport, or with none
  recorded, is not put in a room it cannot be shown to have been in: its room
  stays unknown.
- A message with no date (NULL) is skipped, recorded as `no_timestamp`: read
  as zero it would sit at 2001-01-01, years before anything real. A date of 0
  is Apple's epoch itself and read as such.
"""

import sqlite3
from collections import Counter
from dataclasses import dataclass, field

from conscience.sources import attributed_body
from conscience.sources.base import ChatRecord, HandleRecord, MessageRecord, SourceData

APPLE_EPOCH = 978_307_200  # 2001-01-01T00:00:00Z as a unix timestamp
STYLE_GROUP, STYLE_DIRECT = 43, 45

# What this reader cannot work without. Declared here, next to the queries that
# use it, so the preflight check cannot drift from what ingestion actually reads.
# Columns handled defensively elsewhere (handle.country, message.account,
# message.destination_caller_id) are deliberately absent: they are optional.
REQUIRED_SCHEMA = {
    "message": ("ROWID", "guid", "text", "attributedBody", "date", "is_from_me", "handle_id",
                "service", "cache_has_attachments", "cache_roomnames",
                "associated_message_type", "item_type"),
    "handle": ("ROWID", "id"),
    "chat": ("ROWID", "guid", "chat_identifier", "style", "display_name", "service_name"),
    "chat_message_join": ("chat_id", "message_id"),
    "chat_handle_join": ("chat_id", "handle_id"),
}


def missing_schema(conn) -> list[str]:
    """Tables and columns this reader needs but the database does not have."""
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")}
    missing: list[str] = []
    for table, columns in REQUIRED_SCHEMA.items():
        if table not in tables:
            missing.append(f"table {table}")
            continue
        present = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        missing.extend(f"{table}.{c}" for c in columns if c not in present)
    return missing

# Each message's chat links, counted once for the whole table rather than
# looked up twice per message: without an index on chat_message_join.message_id
# (a copied or rebuilt chat.db may lack one) the per-message lookups each
# scanned the join table.
SOURCE_QUERY = """
SELECT m.ROWID AS id, m.guid, m.text, m.attributedBody, m.date, m.is_from_me,
       h.id AS sender, m.service, m.cache_has_attachments, m.cache_roomnames,
       m.associated_message_type, m.item_type,
       j.chat_id AS chat_id, coalesce(j.links, 0) AS chat_links
FROM message m
LEFT JOIN handle h ON h.ROWID = m.handle_id
LEFT JOIN (SELECT message_id, min(chat_id) AS chat_id, count(*) AS links
           FROM chat_message_join GROUP BY message_id) j ON j.message_id = m.ROWID
ORDER BY m.ROWID
"""


def apple_time_to_unix(value: int) -> int:
    """Any nanosecond value after 2001-01-01T00:01:40 exceeds 1e11; any seconds
    value before the year 5000 is below it, so magnitude picks the unit."""
    seconds = value // 1_000_000_000 if value > 100_000_000_000 else value
    return seconds + APPLE_EPOCH


@dataclass
class _Chat:
    id: int
    kind: str
    service: str | None
    identifier: str | None
    members: list[str] = field(default_factory=list)

    @property
    def counterpart(self) -> str | None:
        if self.kind != "direct":
            return None
        return self.members[0] if len(self.members) == 1 else self.identifier


class IMessageSource:
    """Reads a macOS chat.db snapshot (opened read-only)."""

    name = "imessage_mac"

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def read(self) -> SourceData:
        chats, by_identifier = self._load_chats()
        direct_by_handle: dict[str, list[_Chat]] = {}
        for chat in chats.values():
            if chat.counterpart:
                direct_by_handle.setdefault(chat.counterpart, []).append(chat)

        counts: Counter = Counter()
        skipped: list[tuple[str, str]] = []
        records = list(self._messages(chats, by_identifier, direct_by_handle, counts, skipped))
        return SourceData(
            chats=[ChatRecord(source_id=str(c.id), kind=c.kind, members=tuple(sorted(c.members)),
                              guid=g, identifier=c.identifier, name=n, transport=c.service)
                   for c, g, n in self._chat_meta(chats)],
            messages=records,
            handles=self._handles(),
            self_handles=self._self_handles(),
            counts=dict(counts),
            skipped=skipped,
        )

    def _handles(self) -> list[HandleRecord]:
        """One record per handle string. A handle can appear once per service;
        keep the first non-empty country as the region hint."""
        # `country` arrived in a later macOS; without it, local-form numbers
        # fall back to the region most other handles carry.
        columns = {r[1] for r in self.conn.execute("PRAGMA table_info(handle)")}
        country_col = "country" if "country" in columns else "NULL"
        service_col = "service" if "service" in columns else "NULL"

        seen: dict[str, HandleRecord] = {}
        for raw, country, service in self.conn.execute(
            f"SELECT id, {country_col}, {service_col} FROM handle ORDER BY ROWID"
        ):
            if not raw:
                continue
            existing = seen.get(raw)
            if existing is None:
                seen[raw] = HandleRecord(raw, (country or "").upper() or None, service)
            elif existing.region is None and country:
                seen[raw] = HandleRecord(raw, country.upper(), existing.transport)
        return list(seen.values())

    @staticmethod
    def _strip_prefix(value: str) -> str:
        """Apple stores the sending account as `tel:+1…`, `E:a@b.com`, `P:+1…`."""
        for prefix in ("tel:", "mailto:", "E:", "P:", "e:", "p:"):
            if value.startswith(prefix):
                return value[len(prefix):]
        return value

    def _self_handles(self) -> list[str]:
        """Which addresses this account sent from — i.e. the owner's own handles."""
        found: list[str] = []
        columns = {r[1] for r in self.conn.execute("PRAGMA table_info(message)")}
        for column in ("destination_caller_id", "account"):
            if column not in columns:
                continue
            for (value,) in self.conn.execute(
                f"SELECT DISTINCT {column} FROM message"
                f" WHERE is_from_me = 1 AND {column} IS NOT NULL AND {column} != ''"
            ):
                cleaned = self._strip_prefix(value.strip())
                if cleaned and cleaned not in found:
                    found.append(cleaned)
        return found

    # --- chats ---------------------------------------------------------------

    def _load_chats(self) -> tuple[dict[int, _Chat], dict[str, list[int]]]:
        members: dict[int, list[str]] = {}
        for chat_id, handle in self.conn.execute(
            "SELECT DISTINCT j.chat_id, h.id FROM chat_handle_join j"
            " JOIN handle h ON h.ROWID = j.handle_id"
        ):
            members.setdefault(chat_id, []).append(handle)

        self._meta: dict[int, tuple[str, str | None]] = {}
        chats: dict[int, _Chat] = {}
        by_identifier: dict[str, list[int]] = {}      # one identifier, perhaps several chats
        for chat_id, guid, identifier, style, name, service in self.conn.execute(
            "SELECT ROWID, guid, chat_identifier, style, display_name, service_name FROM chat"
        ):
            mem = sorted(members.get(chat_id, []))
            if style == STYLE_GROUP:
                kind = "group"
            elif style == STYLE_DIRECT:
                kind = "direct"
            else:
                kind = "group" if len(mem) > 1 else "direct"
            chats[chat_id] = _Chat(chat_id, kind, service, identifier, mem)
            self._meta[chat_id] = (guid, name or None)
            if identifier:
                by_identifier.setdefault(identifier, []).append(chat_id)
        return chats, by_identifier

    def _chat_meta(self, chats: dict[int, _Chat]):
        for chat_id, chat in chats.items():
            guid, name = self._meta[chat_id]
            yield chat, guid, name

    # --- messages ------------------------------------------------------------

    @staticmethod
    def _infer_direct_chat(sender: str | None, service: str | None,
                           direct_by_handle: dict[str, list[_Chat]]) -> _Chat | None:
        """The sender's direct chat, when exactly one fits (preferring the same service)."""
        candidates = direct_by_handle.get(sender or "", [])
        same_service = [c for c in candidates if c.service == service]
        if len(same_service) == 1:
            return same_service[0]
        if len(candidates) == 1:
            return candidates[0]
        return None

    @staticmethod
    def _room(roomname: str, service: str | None, chats: dict[int, _Chat],
              by_identifier: dict[str, list[int]]) -> _Chat | None:
        """The chat an unlinked group message's room name stands for: the one
        chat with that identifier on the message's own transport. None when the
        message has no transport recorded, or no chat or several fit."""
        if not service:
            return None
        fits = [chats[i] for i in by_identifier.get(roomname, []) if chats[i].service == service]
        return fits[0] if len(fits) == 1 else None

    def _messages(self, chats, by_identifier, direct_by_handle, counts, skipped):
        for r in self.conn.execute(SOURCE_QUERY):
            (mid, guid, raw_text, blob, date, is_from_me, sender, service,
             has_attachment, roomname, assoc_type, item_type, chat_id, chat_links) = r
            source_id = str(mid)
            counts["source_rows"] += 1
            if assoc_type:
                counts["skipped_tapbacks"] += 1
                continue
            if item_type:
                counts["skipped_system_items"] += 1
                continue

            is_from_me = bool(is_from_me)
            sender = None if is_from_me else sender
            if not is_from_me and not sender:
                skipped.append((source_id, "unknown_sender"))
                counts["skipped_unknown_sender"] += 1
                continue
            if date is None:             # no date: kept out of the timeline, and recorded
                skipped.append((source_id, "no_timestamp"))
                counts["skipped_no_timestamp"] += 1
                continue

            misses: list[str] = []
            if chat_links > 1:
                misses.append("multi_chat")

            # Which chat, and is it direct or group? Multiple links are
            # ambiguous, so those rows are re-resolved from room name or sender
            # rather than attributed by ROWID order.
            chat = chats.get(chat_id) if chat_id is not None and chat_links == 1 else None
            if chat is not None:
                link = "linked"
            elif roomname:
                chat = self._room(roomname, service, chats, by_identifier)
                link = "inferred" if chat else "unlinked"
            else:
                chat = None if is_from_me else self._infer_direct_chat(sender, service, direct_by_handle)
                link = "inferred" if chat else "unlinked"
            kind = chat.kind if chat else ("group" if roomname else "direct")
            counts[f"chat_{link}"] += 1

            counterpart = None
            if kind == "direct":
                counterpart = sender if not is_from_me else (chat.counterpart if chat else None)
                if counterpart is None:
                    misses.append("unknown_recipient")

            # Text: the column first, then the archived blob.
            text = attributed_body.clean(raw_text)
            text_source = "text" if text else "none"
            if text is None and blob:
                decoded = attributed_body.decode(blob)
                if decoded is None:
                    misses.append("decode_failed")
                text = attributed_body.clean(decoded)
                text_source = "attributedBody" if text else "none"
            counts[f"text_from_{text_source}"] += 1
            has_attachment = bool(has_attachment)
            if text is None and not has_attachment:
                misses.append("no_text")

            yield MessageRecord(
                source_id=source_id,
                ts_unix=apple_time_to_unix(date),
                is_from_me=is_from_me,
                chat_kind=kind,
                chat_link=link,
                chat_source_id=str(chat.id) if chat else None,
                sender=sender,
                counterpart=counterpart,
                transport=service,
                text=text,
                text_source=text_source,
                has_attachment=has_attachment,
                misses=tuple(misses),
            )
