"""The contract every message source implements.

A source reads one history (iMessage on this Mac, an iPhone backup, a WhatsApp
export...) and yields records in one canonical shape. The pipeline writes those
records; nothing downstream of it knows which app the messages came from, so
adding a source never touches M2-M8.

Handles must be globally meaningful, because M2 merges people across sources:
a phone number in E.164 (`+15551234567`), an email address, or otherwise
`<scheme>:<id>` (e.g. `discord:1234567890`). Two sources that use phone numbers
therefore merge into one person for free; username-based ones cannot, and M2
treats that as a separate problem.
"""

from dataclasses import dataclass, field
from typing import Iterable, Protocol, runtime_checkable

CHAT_KINDS = ("direct", "group")
CHAT_LINKS = ("linked", "inferred", "unlinked")
TEXT_SOURCES = ("text", "attributedBody", "none")
MISS_REASONS = ("no_text", "decode_failed", "unknown_recipient", "unknown_sender", "multi_chat",
                "no_timestamp")


@dataclass(frozen=True)
class ChatRecord:
    """A conversation. `source_id` is unique within the source, any format."""

    source_id: str
    kind: str                                  # direct | group
    members: tuple[str, ...] = ()              # handles, excluding the account owner
    guid: str | None = None
    identifier: str | None = None              # the source's own name for the chat
    name: str | None = None                    # group display name
    transport: str | None = None               # iMessage, SMS, RCS, ...


@dataclass(frozen=True)
class MessageRecord:
    """One message, already resolved to a chat, a direction, and its text."""

    source_id: str
    ts_unix: int
    is_from_me: bool
    chat_kind: str                             # direct | group
    chat_link: str                             # how the chat was determined
    chat_source_id: str | None = None          # None when the chat is unknown
    sender: str | None = None                  # None when sent by the owner
    counterpart: str | None = None             # direct chats: the other person
    transport: str | None = None
    text: str | None = None
    text_source: str = "none"
    has_attachment: bool = False
    misses: tuple[str, ...] = ()               # data problems worth recording


@dataclass(frozen=True)
class HandleRecord:
    """A handle as the source knows it, with what the source knows about it.

    `region` is an ISO country code used to parse phone numbers written in
    local form ("(555) 123-4567"); without it such a number is ambiguous.
    """

    raw: str
    region: str | None = None
    transport: str | None = None


@dataclass
class SourceData:
    chats: list[ChatRecord]
    messages: Iterable[MessageRecord]
    handles: list[HandleRecord] = field(default_factory=list)
    self_handles: list[str] = field(default_factory=list)     # the account owner's own
    counts: dict[str, int] = field(default_factory=dict)      # for the ingest report
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (source_id, reason)


@runtime_checkable
class Source(Protocol):
    """Read a history into canonical records. No database writes."""

    name: str

    def read(self) -> SourceData:
        ...
