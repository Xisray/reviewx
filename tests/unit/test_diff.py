"""Unified diff validation, line addressing and prompt rendering."""

import pytest

from reviewx.domain.diff import DiffLine, DiffTooLargeError, InvalidDiffError, parse_diff

HEADER = "--- a/app.py\n+++ b/app.py\n"
PATCH = HEADER + "@@ -40,2 +40,2 @@ fn\n context\n-old\n+new\n"
LIMIT = 500_000


def test_positions_and_rendering() -> None:
    """Distinguish physical patch lines from source and target numbers."""
    diff = parse_diff(PATCH + "@@ -50,0 +51 @@\n+last", max_diff_bytes=LIMIT)
    first, second = diff.files[0].hunks
    assert first.lines == (
        DiffLine(" ", "context", 4, 40, 40),
        DiffLine("-", "old", 5, 41, None),
        DiffLine("+", "new", 6, None, 41),
    )
    assert second.lines == (DiffLine("+", "last", 8, None, 51),)
    assert diff.added_lines == {("app.py", 41), ("app.py", 51)}
    assert diff.render() == (
        "### FILE: app.py\n   40 |  context\n      | -old\n   41 | +new\n   51 | +last"
    )


def test_mixed_files() -> None:
    """Keep original positions across skipped files, renames and additions."""
    patch = (
        PATCH.replace("app.py", "docs.md")
        + "diff --git a/old.py b/new name.py\nsimilarity index 70%\n"
        "rename from old.py\nrename to new name.py\n"
        "--- a/old.py\n+++ b/new name.py\n@@ -1 +1 @@\n-a\n+b\n"
        "--- /dev/null\n+++ b/api.pyi\n@@ -0,0 +1 @@\n+stub\n"
    ).replace("\n", "\r\n")
    diff = parse_diff(patch, max_diff_bytes=LIMIT)
    assert diff.original == patch
    assert [file.path for file in diff.files] == ["new name.py", "api.pyi"]
    assert diff.added_lines == {("new name.py", 1), ("api.pyi", 1)}
    assert diff.files[1].hunks[0].lines[0].diff_line == 19
    assert "docs.md" not in diff.render()
    assert "\r" not in diff.render()


def test_deleted_file() -> None:
    """Represent deletions without inventing target lines."""
    patch = "--- a/gone.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-old\n"
    diff = parse_diff(patch, max_diff_bytes=LIMIT)
    assert diff.files[0].path == "gone.py"
    assert not diff.added_lines
    assert diff.render().endswith("      | -old")


def test_no_newline_markers() -> None:
    """Skip metadata but preserve physical positions and indentation."""
    marker = "\\ No newline at end of file\n"
    patch = HEADER + "@@ -1 +1 @@\n-old\n" + marker + "+    new\n" + marker
    diff = parse_diff(patch, max_diff_bytes=LIMIT)
    assert diff.files[0].hunks[0].lines[-1] == DiffLine("+", "    new", 6, None, 1)
    assert "No newline" not in diff.render()


@pytest.mark.parametrize(
    ("target", "expected"),
    [('"b/\\320\\260.py"', "\u0430.py"), ("main.py", "main.py"), ("b/module.py", "module.py")],
)
def test_paths(target: str, expected: str) -> None:
    """Resolve quoted Git names and simple unified diff paths."""
    patch = f"--- /dev/null\n+++ {target}\n@@ -0,0 +1 @@\n+pass\n"
    assert parse_diff(patch, max_diff_bytes=LIMIT).files[0].path == expected


def test_size_in_bytes() -> None:
    """Use UTF-8 bytes before filtering other languages."""
    patch = PATCH.replace("app.py", "текст.txt") + PATCH
    size = len(patch.encode())
    assert parse_diff(patch, max_diff_bytes=size).original == patch
    with pytest.raises(DiffTooLargeError):
        parse_diff(patch, max_diff_bytes=size - 1)


@pytest.mark.parametrize(
    "patch",
    [
        "",
        "garbage",
        HEADER,
        PATCH.replace("app.py", "app.js"),
        "diff --git a/old.py b/new.py\nrename from old.py\nrename to new.py\n",
        "Binary files a/app.py and b/app.py differ\n",
        HEADER + "@@ -1 +1 @@\n unchanged\n",
        HEADER + "@@ -1 +1 @@\n-secret\n",
        HEADER + "@@ -1 +1 @@\nsecret\n",
        HEADER + "@@ -1 +0 @@\n-a\n+b\n",
        PATCH + "+unexpected\n",
        PATCH + "@@ -41 +41 @@\n-a\n+b\n",
        "diff --git a/app.py b/app.py\n@@ -1 +1 @@\n-a\n+b\n",
        PATCH + "--- stray.py\n",
        PATCH + HEADER,
        PATCH + "@@ -broken @@\n",
        PATCH.replace("-old", "-old\n\\ bogus"),
        PATCH.replace("a/app.py", ""),
        PATCH.replace("b/app.py", '"b/invalid\\n.py"'),
        PATCH + "\ud800",
    ],
)
def test_invalid_diff(patch: str) -> None:
    """Reject malformed or irrelevant patches without exposing input."""
    with pytest.raises(InvalidDiffError) as error:
        parse_diff(patch, max_diff_bytes=LIMIT)
    assert "secret" not in str(error.value)


@pytest.mark.parametrize(
    "body",
    [
        "@@ -0,0 +1,2 @@\n+only one",
        "@@ -0,0 +1 @@\n+one\n+extra",
        "@@ -0,0 +0 @@\n+zero",
        "@@ -0,0 +999999999999999999999999 @@\n+huge",
        "@@ -0,0 +1 @@\n\\ No newline at end of file\n+one",
        "@@ -0,0 +1 @@\n+one\n\\ No newline at end of file\n\\ No newline at end of file",
    ],
)
def test_invalid_run(body: str) -> None:
    """Check declared lengths, starting coordinates and marker placement."""
    with pytest.raises(InvalidDiffError):
        parse_diff(HEADER + body, max_diff_bytes=LIMIT)
