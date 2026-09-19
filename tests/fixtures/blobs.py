"""Synthetic attributedBody blobs in the real on-disk layout.

The prefixes are the exact bytes that precede the text in real chat.db blobs
(they contain only Apple class names). The suffix is the common single-attribute
tail (__kIMMessagePartAttributeName = 0). No real message content is used.
"""

IMMUTABLE_PREFIX = bytes.fromhex(
    "040b73747265616d747970656481e803840140848484124e5341747472696275746564537472696e67"
    "008484084e534f626a656374008592848484084e53537472696e67019484012b"
)
MUTABLE_PREFIX = bytes.fromhex(
    "040b73747265616d747970656481e803840140848484194e534d757461626c6541747472696275746564"
    "537472696e67008484124e5341747472696275746564537472696e67008484084e534f626a6563740085"
    "928484840f4e534d757461626c65537472696e67018484084e53537472696e67019584012b"
)


IMMUTABLE_REFS = (0x94, 0x96, 0x94, 0x99)
MUTABLE_REFS = (0x95, 0x98, 0x95, 0x9B)  # both verified against real blob structure


def _int(n: int) -> bytes:
    """typedstream integer: one byte, or 0x81 + int16 LE, or 0x82 + int32 LE."""
    if -0x6E <= n < 0x80:
        return bytes([n & 0xFF])
    if -0x8000 <= n < 0x8000:
        return b"\x81" + n.to_bytes(2, "little", signed=True)
    return b"\x82" + n.to_bytes(4, "little", signed=True)


def _suffix(utf16_len: int, refs: tuple[int, int, int, int]) -> bytes:
    """refs are back-references into typedstream's shared tables; they shift
    with how many classes the prefix introduced."""
    dict_ref, key_ref, num_ref, int_ref = refs
    return (
        b"\x86\x84\x02iI\x01" + _int(utf16_len)
        + b"\x92\x84\x84\x84\x0cNSDictionary\x00" + bytes([dict_ref]) + b"\x84\x01i\x01"
        + b"\x92\x84" + bytes([key_ref, key_ref]) + b"\x1d__kIMMessagePartAttributeName"
        + b"\x86\x92\x84\x84\x84\x08NSNumber\x00\x84\x84\x07NSValue\x00" + bytes([num_ref])
        + b"\x84\x01*\x84" + bytes([int_ref, int_ref]) + b"\x00\x86\x86\x86"
    )


def make_blob(text: str, mutable: bool = False) -> bytes:
    payload = text.encode("utf-8")
    utf16_len = len(text.encode("utf-16-le")) // 2
    if mutable:
        return MUTABLE_PREFIX + _int(len(payload)) + payload + _suffix(utf16_len, MUTABLE_REFS)
    return IMMUTABLE_PREFIX + _int(len(payload)) + payload + _suffix(utf16_len, IMMUTABLE_REFS)
