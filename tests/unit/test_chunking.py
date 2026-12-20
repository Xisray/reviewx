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


def test_large_insertion() -> None:
    """Preserve UTF-8 bytes and addresses across batches and six-digit numbers."""
    path = "код.py"
    header = f"### FILE: {path}\n"
    patch = f"--- a/{path}\r\n+++ b/{path}\r\n@@ -99998,0 +99999,4100 @@\r\n"
    patch += "+тест\r\n" * 4099 + "+++ last"
    diff = parse_diff(patch, max_diff_bytes=500_000)
    limit = 32_000
    chunks = split_diff(diff, max_chunk_bytes=limit)
    assert all(c.text.startswith(header) and len(c.text.encode()) <= limit for c in chunks)
    assert header + "\n".join(c.text[len(header) :] for c in chunks) == diff.render()
    assert sum(len(c.added_lines) for c in chunks) == 4100
    assert (path, 99999) in chunks[0].added_lines
    assert (path, 104098) in chunks[-1].added_lines
    assert not chunks[0].added_lines & chunks[-1].added_lines
    assert frozenset().union(*(c.added_lines for c in chunks)) == diff.added_lines


@pytest.mark.parametrize("adding", [True, False])
def test_single_run_limit(adding: bool) -> None:
    """Fit exactly one rendered row, including its header, per part."""
    body = "@@ -0,0 +1,2 @@\n+a\n+b" if adding else "@@ -1,2 +0,0 @@\n-a\n-b"
    diff = parse_diff("--- a/x.py\n+++ b/x.py\n" + body, max_diff_bytes=100)
    limit = len(HEADER + "    1 | +a")
    first, second = split_diff(diff, max_chunk_bytes=limit)
    assert first.text + "\n" + second.text.removeprefix(HEADER) == diff.render()
    assert first.added_lines | second.added_lines == diff.added_lines
    for size in (limit - 1, len(HEADER)):
        with pytest.raises(DiffTooLargeError):
            split_diff(diff, max_chunk_bytes=size)


def test_mixed_chunk_addresses() -> None:
    """Deletions consume bytes, context consumes numbers, only additions accept findings."""
    patch = "--- a/x.py\n+++ b/x.py\n@@ -30,4 +30,4 @@\n a\n-b\n-c\n+d\n e\n+f"
    diff = parse_diff(patch, max_diff_bytes=1000)
    chunks = split_diff(diff, max_chunk_bytes=len(HEADER + "   30 |  a\n      | -b"))
    assert [set(chunk.added_lines) for chunk in chunks] == [set(), {("x.py", 31)}, {("x.py", 33)}]
    assert ("x.py", 32) not in chunks[-1].added_lines
    assert HEADER + "\n".join(c.text.removeprefix(HEADER) for c in chunks) == diff.render()
