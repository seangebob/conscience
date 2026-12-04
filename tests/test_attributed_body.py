import pytest

from conscience.sources.attributed_body import HEADER, clean, decode, decode_by_markers
from conscience.demo.blobs import make_blob

TEXTS = [
    "hi",
    "x" * 127,            # largest single-byte length
    "x" * 128,            # 0x81 + int16 length
    "y" * 40_000,         # 0x82 + int32 length
    "emoji 🎉 and ünïcödé",
    "line one\nline two",
]


@pytest.mark.parametrize("mutable", [False, True], ids=["NSAttributedString", "NSMutableAttributedString"])
@pytest.mark.parametrize("text", TEXTS, ids=lambda t: f"len{len(t)}")
def test_library_and_markers_agree(text, mutable):
    blob = make_blob(text, mutable)
    assert blob.startswith(HEADER)
    assert decode(blob) == text
    assert decode_by_markers(blob) == text


def test_falls_back_to_markers_when_library_rejects_blob():
    blob = make_blob("still readable")
    truncated = blob[: blob.index(b"still readable") + len("still readable")]  # tail cut off
    assert decode(truncated) == "still readable"


@pytest.mark.parametrize("blob", [None, b"", b"not a typedstream", HEADER + b"\x00\x01garbage"])
def test_unreadable_blobs_return_none(blob):
    assert decode(blob) is None


def test_markers_reject_length_past_end():
    blob = make_blob("abc")
    i = blob.index(b"+") + 1
    corrupted = blob[:i] + bytes([0x7F]) + blob[i + 1:i + 4]  # claims 127 bytes, has 3
    assert decode_by_markers(corrupted) is None


def test_markers_reject_invalid_utf8():
    blob = make_blob("ab")
    i = blob.index(b"+") + 2
    assert decode_by_markers(blob[:i] + b"\xff\xfe" + blob[i + 2:]) is None


def test_markers_require_typedstream_header():
    assert decode_by_markers(b"NSString\x00\x00\x00\x00+\x04junk") is None


def test_markers_reject_stray_plus_before_payload_marker():
    blob = make_blob("actual")
    gap = blob.index(b"NSString") + len(b"NSString")
    corrupted = blob[:gap] + b"+\x04junk" + blob[gap + 5:]
    assert decode(corrupted) is None


@pytest.mark.parametrize("raw, expected", [
    (None, None),
    ("", None),
    ("￼", None),
    ("  ￼ \n", None),
    ("look ￼", "look"),
    ("  hello  ", "hello"),
])
def test_clean(raw, expected):
    assert clean(raw) == expected
