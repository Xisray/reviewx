"""Chunk boundaries, UTF-8 accounting and local finding validation."""

import pytest

from reviewx.domain.chunking import split_diff
from reviewx.domain.diff import DiffTooLargeError, parse_diff
from reviewx.domain.models import Category, ReviewComment, Severity

PATCH = "--- a/x.py\n+++ b/x.py\n@@ -1 +1,2 @@\n-old\n+one\n+two\n"
HEADER = "### FILE: x.py\n"


def test_whole_files() -> None:
    """Keep a second file intact even if its first line fits in the previous part."""
    diff = parse_diff(PATCH + PATCH.replace("x.py", "y.py"), max_diff_bytes=1000)
    size = len(diff.render().encode())
    (whole,) = split_diff(diff, max_chunk_bytes=size)
    assert whole.text == diff.render()
    assert whole.added_lines == diff.added_lines
    first, second = split_diff(diff, max_chunk_bytes=size - 1)
    assert first.text + "\n" + second.text == whole.text
    assert first.added_lines == {("x.py", 1), ("x.py", 2)}
    assert second.added_lines == {("y.py", 1), ("y.py", 2)}


def test_hunk_boundary() -> None:
    """Do not split a hunk that fits in a fresh chunk."""
    diff = parse_diff(PATCH + "@@ -8 +9,2 @@\n context\n+last\n", max_diff_bytes=1000)
    first, second = split_diff(diff, max_chunk_bytes=len(diff.render().encode()) - 1)
    assert first.text.endswith("+two")
    assert second.text == HEADER + "    9 |  context\n   10 | +last"
    assert second.added_lines == {("x.py", 10)}


def test_byte_limit() -> None:
    """Count multibyte path and content bytes and fail before returning partial results."""
    diff = parse_diff(PATCH.replace("x.py", "код.py").replace("two", "тест"), max_diff_bytes=1000)
    limit = len("### FILE: код.py\n    2 | +тест".encode())
    chunks = split_diff(diff, max_chunk_bytes=limit)
    assert len(chunks) == 3
    assert not chunks[0].added_lines
    assert all(len(c.text.encode()) <= limit for c in chunks)
    assert len(chunks[-1].text.encode()) == limit
    with pytest.raises(DiffTooLargeError):
        split_diff(diff, max_chunk_bytes=limit - 1)


def test_location_scope() -> None:
    """Reject findings even on valid additions belonging to a different part."""
    diff = parse_diff(PATCH, max_diff_bytes=1000)
    _, first, second = split_diff(diff, max_chunk_bytes=len(HEADER + "    1 | +one"))
    comment = ReviewComment(
        file="x.py",
        line=1,
        severity=Severity.HIGH,
        category=Category.BUG,
        message="Check",
        confidence=1,
    )
    others = (comment.model_copy(update={"file": "y.py"}), comment.model_copy(update={"line": 2}))
    assert first.filter_comments([*others, comment]) == (comment,)
    assert second.filter_comments([comment, *others]) == (others[1],)
