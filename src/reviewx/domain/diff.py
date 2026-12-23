"""Parse unified diffs into immutable, provider-independent review data."""

import codecs
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import NamedTuple

from unidiff.constants import RE_HUNK_HEADER
from unidiff.errors import UnidiffParseError
from unidiff.patch import PatchedFile, PatchSet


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
    first_line: int
    rows: tuple[str, ...] = field(repr=False)
    kinds: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        """Prevent expanding a huge decimal coordinate into every prompt row."""
        if max(self.source_start, self.target_start) > sys.maxsize:
            raise InvalidDiffError("Line number out of range")

    def iter_lines(self) -> Iterator[DiffLine]:
        """Resolve line numbers on demand, skipping end-of-file markers."""
        source = self.source_start
        for position, target, row in self.numbered_rows():
            yield DiffLine(row[0], row[1:], position, None if row[0] == "+" else source, target)
            source += row[0] != "+"

    def numbered_rows(self) -> Iterator[tuple[int, int | None, str]]:
        """Yield physical position, target number and prefixed text for the prompt."""
        target = self.target_start
        for position, row in enumerate(self.rows, self.first_line):
            if row.startswith("\\"):
                continue
            if row.startswith("-"):
                yield position, None, row
            else:
                yield position, target, row or " "
                target += 1

    @property
    def lines(self) -> tuple[DiffLine, ...]:
        """Materialize the full position information for callers that need it."""
        return tuple(self.iter_lines())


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

    @property
    def added_lines(self) -> frozenset[tuple[str, int]]:
        """Return all commentable addresses for callers needing a complete index."""
        return frozenset(
            (file.path, line.target_line)
            for file in self.files
            for hunk in file.hunks
            for line in hunk.iter_lines()
            if line.kind == "+" and line.target_line is not None
        )

    def render(self) -> str:
        """Render only Python changes for the model."""
        output: list[str] = []
        for file in self.files:
            output.append(f"### FILE: {file.path}")
            for hunk in file.hunks:
                output.extend(line.render() for line in hunk.iter_lines())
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


def _validate_headers(raw: list[str], header: int) -> None:
    source, target = raw[header - 2 : header]
    if not source.startswith("--- ") or not target.startswith("+++ "):
        raise InvalidDiffError("Missing file headers")
    if not source[4:].split("\t", 1)[0] or not target[4:].split("\t", 1)[0]:
        raise InvalidDiffError("Missing file name")


def _validate_boundary(raw: list[str], end: int) -> None:
    # unidiff treats extra lines beyond the declared counts as patch metadata.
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


def _read_hunks(file: PatchedFile, raw: list[str], headers: Iterator[int]) -> tuple[DiffHunk, ...]:
    source_end = target_end = 0
    hunks: list[DiffHunk] = []
    for hunk in file:
        header = next(headers, -1)
        if header < 2:
            raise InvalidDiffError("Missing hunk headers")
        if not hunks:
            _validate_headers(raw, header)
        source = hunk.source_start - bool(hunk.source_length)
        target = hunk.target_start - bool(hunk.target_length)
        if source < source_end or target < target_end:
            raise InvalidDiffError("Invalid or overlapping hunk ranges")
        source_end = source + hunk.source_length
        target_end = target + hunk.target_length
        start = header + 1
        # A marker occupies a physical row but advances neither file counter.
        end = start + hunk.source_length + hunk.added
        cursor = start
        while cursor < end:
            markers = raw[cursor:end].count("\\ No newline at end of file")
            cursor, end = end, end + markers
        _validate_boundary(raw, end)
        hunks.append(
            DiffHunk(
                hunk.source_start,
                hunk.target_start,
                start + 1,
                tuple(raw[start:end]),
            )
        )
    return tuple(hunks)


def _single_hunk(text: str, raw: list[str]) -> DiffFile | None:
    """Validate a single hunk by counting prefixes against both header lengths."""
    header = text.find("\n@@ -")
    if header < 0:
        return None
    index = text.count("\n", 0, header + 1)
    match = RE_HUNK_HEADER.match(raw[index])
    if not match or index < 2:
        return None
    source, old_size = int(match[1]), int(match[2] or 1)
    target, new_size = int(match[3]), int(match[4] or 1)
    if (old_size and not source) or (new_size and not target):
        raise InvalidDiffError("Invalid hunk start")
    count = len(raw) - index - 1
    added = text.count("\n+", header + 1)
    removed = text.count("\n-", header + 1)
    context = count - added - removed
    if not added + removed or (old_size, new_size) != (removed + context, added + context):
        return None
    # Leave blank context, EOF markers and multi-hunk patches to unidiff.
    if context and text.count("\n ", header + 1) != context:
        return None
    _validate_headers(raw, index)
    files = PatchSet.from_string(text[: header + 1], metadata_only=True)
    if len(files) != 1 or files[0].is_binary_file or files[0]:
        return None
    rows = tuple(raw[index + 1 :])
    kinds = "+" * count if added == count else "".join([row[0] for row in rows])
    hunk = DiffHunk(source, target, index + 2, rows, kinds)
    return DiffFile(_path(files[0]), (hunk,))


def _validate_markers(raw: list[str]) -> None:
    for index, row in enumerate(raw):
        if row.startswith("\\") and (
            row != "\\ No newline at end of file"
            or not index
            or raw[index - 1][:1] not in {"+", "-", " ", ""}
        ):
            raise InvalidDiffError("Invalid newline marker")


def _parse_files(text: str) -> tuple[DiffFile, ...]:
    raw = text.split("\n")
    if not raw[-1]:
        raw.pop()
    if "\n\\" in text:
        _validate_markers(raw)
    single = _single_hunk(text, raw)
    if single:
        return (single,) if single.path.endswith((".py", ".pyi")) else ()
    headers = (i for i, row in enumerate(raw) if RE_HUNK_HEADER.match(row))
    files = []
    for file in PatchSet.from_string(text, metadata_only=True):
        if not file or file.is_binary_file:
            continue
        hunks = _read_hunks(file, raw, headers)
        path = _path(file)
        if path.endswith((".py", ".pyi")) and (file.added or file.removed):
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
    return ParsedDiff(diff, files)
