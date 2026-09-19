"""Decode message.attributedBody: the text of messages whose `text` column is empty.

The blob is an NSAttributedString (or NSMutableAttributedString) serialized
with NSArchiver's "typedstream" format — not NSKeyedArchiver, so plist
decoders don't apply. The message text is the first NSString in the archive;
the rest is formatting attributes.
"""

import typedstream
from typedstream.archiving import GenericArchivedObject, TypedGroup, TypedValue
from typedstream.types.foundation import NSString

HEADER = b"\x04\x0bstreamtyped"
OBJECT_REPLACEMENT = "￼"  # stands in for an inline attachment


def decode(blob: bytes | None) -> str | None:
    """Return the message text, or None if the blob holds none or can't be read."""
    if not blob:
        return None
    try:
        return _first_string(typedstream.unarchive_from_data(blob))
    except Exception:
        return decode_by_markers(blob)


def _first_string(obj, depth: int = 0) -> str | None:
    if depth > 16:
        return None
    if isinstance(obj, NSString):
        return obj.value
    if isinstance(obj, str):
        return obj
    if isinstance(obj, TypedValue):
        return _first_string(obj.value, depth + 1)
    if isinstance(obj, TypedGroup):
        children = obj.values
    elif isinstance(obj, GenericArchivedObject):
        children = obj.contents
    else:
        return None
    for child in children:
        found = _first_string(child, depth + 1)
        if found is not None:
            return found
    return None


def decode_by_markers(blob: bytes) -> str | None:
    """Fallback for blobs the library rejects: find the NSString payload directly.

    Layout after the class name: ... "NSString" <4 bytes> "+" <length> <utf-8>,
    where <length> is one byte, or 0x81 + uint16 LE, or 0x82 + uint32 LE.
    """
    if not blob.startswith(HEADER):
        return None
    start = blob.find(b"NSString")
    if start < 0:
        return None
    # The four bytes between the class name and payload marker are fixed
    # typedstream metadata. Searching for any later '+' can mistake corrupt
    # metadata or payload bytes for the NSString marker and return wrong text.
    plus = start + len(b"NSString") + 4
    if plus >= len(blob) or blob[plus] != ord("+") or plus + 1 >= len(blob):
        return None
    i = plus + 1
    marker = blob[i]
    if marker == 0x81:
        length, i = int.from_bytes(blob[i + 1:i + 3], "little"), i + 3
    elif marker == 0x82:
        length, i = int.from_bytes(blob[i + 1:i + 5], "little"), i + 5
    else:
        length, i = marker, i + 1
    payload = blob[i:i + length]
    if len(payload) != length:
        return None
    try:
        return payload.decode("utf-8")
    except UnicodeDecodeError:
        return None


def clean(text: str | None) -> str | None:
    """Drop attachment placeholders and surrounding whitespace; empty becomes None."""
    if text is None:
        return None
    text = text.replace(OBJECT_REPLACEMENT, "").strip()
    return text or None
