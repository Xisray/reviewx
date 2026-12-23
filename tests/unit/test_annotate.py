"""Patch annotation and preservation of original line positions."""

import pytest

from reviewx.domain.annotate import annotate_diff
from reviewx.domain.diff import parse_diff
from reviewx.domain.models import Category, ReviewComment, Severity

PATCH = "--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,2 @@\n context\n-old\n+new"
COMMENT = ReviewComment(
    file="x.py",
    line=2,
    severity=Severity.HIGH,
    category=Category.BUG,
    message="Missing\r\ncheck",
    suggestion="Test\nfirst",
    confidence=1,
)


@pytest.mark.parametrize("ending", ["\r\n", "\n"])
@pytest.mark.parametrize("trailing", ["", "\n"])
def test_line_endings(ending: str, trailing: str) -> None:
    """Preserve CRLF, LF and absence of a final newline with multiple notes."""
    original = (PATCH + trailing).replace("\n", ending)
    diff = parse_diff(original, max_diff_bytes=1000)
    second = COMMENT.model_copy(update={"message": "Second", "suggestion": None})
    annotated = annotate_diff(diff, [COMMENT, second])
    expected = (
        PATCH + "\n#REVIEW [HIGH][bug] Missing check\n#REVIEW suggestion: Test first"
        "\n#REVIEW [HIGH][bug] Second" + trailing
    )
    assert annotated == expected.replace("\n", ending)
    assert diff.original == original


def test_mixed_patch() -> None:
    """Locate additions across ignored files, Unicode separators and repeated numbers."""
    prefix = PATCH.replace("x.py", "x.txt").replace("context", "a\u2028b") + "\n"
    suffix = "\n\\ No newline at end of file\n" + PATCH.replace("x.py", "y.py")
    original = prefix + PATCH + suffix
    diff = parse_diff(original, max_diff_bytes=1000)
    assert annotate_diff(diff, [COMMENT]) == (
        prefix
        + PATCH
        + "\n#REVIEW [HIGH][bug] Missing check\n#REVIEW suggestion: Test first"
        + suffix
    )


def test_ignore_unaddressable_comments() -> None:
    """Return original bytes for no findings or findings on non-added lines."""
    diff = parse_diff(PATCH, max_diff_bytes=1000)
    assert annotate_diff(diff, []) == PATCH
    assert annotate_diff(diff, [COMMENT.model_copy(update={"line": 1})]) == PATCH


def test_sparse_insertion() -> None:
    """Place a note at a nonzero offset without adding a trailing newline."""
    original = "--- a/x.py\r\n+++ b/x.py\r\n@@ -50,0 +51,3 @@\r\n+a\r\n+b\r\n+c"
    diff = parse_diff(original, max_diff_bytes=1000)
    note = COMMENT.model_copy(update={"line": 53, "suggestion": None})
    assert annotate_diff(diff, [note]) == original + "\r\n#REVIEW [HIGH][bug] Missing check"
