"""Parse unified diffs into immutable, provider-independent review data."""

import codecs
from dataclasses import dataclass, field
from typing import NamedTuple

from unidiff.constants import RE_HUNK_HEADER
from unidiff.errors import UnidiffParseError
from unidiff.patch import Hunk, PatchedFile, PatchSet


class InvalidDiffError(ValueError):
    """The input is malformed or contains no Python changes."""


class DiffTooLargeError(ValueError):
    """The original UTF-8 input exceeds the configured byte limit."""


class DiffLine(NamedTuple):
    """One code line with one-based positions in the patch and file versions."""

    kind: str
    text: str
    diff_line: int
    source_line: int | None
    target_line: int | None

    def render(self) -> str:
        """Show the new line number unless the line was deleted."""
        number = str(self.target_line) if self.target_line is not None else ""
        return f"{number:>5} | {self.kind}{self.text}"


@dataclass(frozen=True, slots=True)
class DiffHunk:
    """A contiguous block of changes with unchanged context."""

    source_start: int
    target_start: int
    lines: tuple[DiffLine, ...] = field(repr=False)


@dataclass(frozen=True, slots=True)
class DiffFile:
    """A Python file under its new path, or its old path for deletions."""

    path: str
    hunks: tuple[DiffHunk, ...]


@dataclass(frozen=True, slots=True)
class ParsedDiff:
    """Original input and reviewable files in patch order."""

    original: str = field(repr=False)
    files: tuple[DiffFile, ...]
    added_lines: frozenset[tuple[str, int]] = field(repr=False)

    def render(self) -> str:
        """Render only Python changes for the model."""
        output: list[str] = []
        for file in self.files:
            output.append(f"### FILE: {file.path}")
            for hunk in file.hunks:
                output.extend(line.render() for line in hunk.lines)
        return "\n".join(output)


def _path(file: PatchedFile) -> str:
    name = file.target_file if file.target_file != "/dev/null" else file.source_file
    if name.startswith('"') and name.endswith('"'):
        # Git quotes non-ASCII path bytes as octal escape sequences.
        name = codecs.escape_decode(name[1:-1].encode())[0].decode()
    if file.target_file != file.source_file:
        name = name.removeprefix("a/" if file.target_file == "/dev/null" else "b/")
    if not name or any(c in name for c in "\r\n\0"):
        raise InvalidDiffError("Invalid file path")
    return name


def _lines(hunk: Hunk) -> tuple[DiffLine, ...]:
    return tuple(
        DiffLine(
            line.line_type,
            line.value.removesuffix("\n"),
            line.diff_line_no,
            line.source_line_no,
            line.target_line_no,
        )
        for line in hunk
        if line.diff_line_no is not None and line.line_type in {"+", "-", " "}
    )


def _validate_headers(raw: list[str], start: int) -> None:
    source, target = raw[start - 4 : start - 2]
    if not source.startswith("--- ") or not target.startswith("+++ "):
        raise InvalidDiffError("Missing file headers")
    if not source[4:].split("\t", 1)[0] or not target[4:].split("\t", 1)[0]:
        raise InvalidDiffError("Missing file name")


def _validate_hunks(file: PatchedFile, raw: list[str]) -> None:
    source_end = target_end = 0
    for index, hunk in enumerate(file):
        start = hunk[0].diff_line_no if hunk else None
        if start is None or start < 4:
            raise InvalidDiffError("Missing hunk body or headers")
        if index == 0:
            _validate_headers(raw, start)
        # Empty ranges refer to the position immediately after the given line.
        source = hunk.source_start - bool(hunk.source_length)
        target = hunk.target_start - bool(hunk.target_length)
        if source < source_end or target < target_end:
            raise InvalidDiffError("Invalid or overlapping hunk ranges")
        source_end = source + hunk.source_length
        target_end = target + hunk.target_length
        _validate_boundary(hunk, raw)


def _validate_boundary(hunk: Hunk, raw: list[str]) -> None:
    # unidiff treats extra lines beyond the declared counts as patch metadata.
    end = next((line.diff_line_no for line in reversed(hunk) if line.diff_line_no), None)
    if end is None:
        raise InvalidDiffError("Empty hunk")
    if raw[end : end + 1] == ["\\ No newline at end of file"]:
        end += 1
    while end < len(raw) and not raw[end]:
        end += 1
    if end == len(raw):
        return
    if raw[end].startswith("--- "):
        if end + 1 >= len(raw) or not raw[end + 1].startswith("+++ "):
            raise InvalidDiffError("Incomplete file headers")
        end += 2
    if end < len(raw) and RE_HUNK_HEADER.match(raw[end]):
        return
    if end >= len(raw) or not raw[end].startswith(("diff --git ", "Index: ")):
        raise InvalidDiffError("Unexpected content after hunk")


def _parse_files(text: str) -> tuple[DiffFile, ...]:
    raw = text.split("\n")
    if any(row.startswith("\\") and row != "\\ No newline at end of file" for row in raw):
        raise InvalidDiffError("Invalid newline marker")
    files = []
    for file in PatchSet.from_string(text):
        if not file or file.is_binary_file:
            continue
        _validate_hunks(file, raw)
        path = _path(file)
        if not path.endswith((".py", ".pyi")):
            continue
        hunks = tuple(DiffHunk(h.source_start, h.target_start, _lines(h)) for h in file)
        if any(line.kind != " " for h in hunks for line in h.lines):
            files.append(DiffFile(path, hunks))
    return tuple(files)


def parse_diff(diff: str, *, max_diff_bytes: int) -> ParsedDiff:
    """Validate a unified diff and retain Python changes.

    Args:
        diff: Original patch, including non-Python files.
        max_diff_bytes: UTF-8 byte limit before filtering or normalization.

    Raises:
        DiffTooLargeError: The input exceeds the byte limit.
        InvalidDiffError: The patch is malformed or has no changed Python lines.
    """
    try:
        size = len(diff.encode())
    except UnicodeEncodeError:
        raise InvalidDiffError("Invalid UTF-8 input") from None
    if size > max_diff_bytes:
        raise DiffTooLargeError("Diff exceeds the configured size limit")
    try:
        files = _parse_files(diff.replace("\r\n", "\n"))
    except (UnidiffParseError, ValueError):
        raise InvalidDiffError("Malformed unified diff") from None
    if not files:
        raise InvalidDiffError("No changed Python lines")
    added = frozenset(
        (file.path, line.target_line)
        for file in files
        for hunk in file.hunks
        for line in hunk.lines
        if line.kind == "+" and line.target_line is not None
    )
    return ParsedDiff(diff, files, added)
