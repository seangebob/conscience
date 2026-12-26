# The contract every message source implements. Handles must be globally meaningful (E.164, email or
# <scheme>:<id>), as M2 merges across sources.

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
    # A handle as the source knows it. `region` is the country used to parse local phone numbers.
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
