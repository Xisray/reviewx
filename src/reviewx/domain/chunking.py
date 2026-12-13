"""Split rendered Python changes without losing line addresses."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

from reviewx.domain.diff import DiffFile, DiffTooLargeError, ParsedDiff
from reviewx.domain.models import ReviewComment


@dataclass(frozen=True, slots=True)
class DiffChunk:
    """One prompt fragment and the exact locations it can receive comments on."""

    text: str = field(repr=False)
    added_lines: frozenset[tuple[str, int]] = field(repr=False)

    def filter_comments(self, comments: Iterable[ReviewComment]) -> tuple[ReviewComment, ...]:
        """Retain only findings on additions in this fragment, in response order."""
        return tuple(c for c in comments if (c.file, c.line) in self.added_lines)


def _file_parts(file: DiffFile, limit: int) -> Iterator[DiffChunk]:
    header = f"### FILE: {file.path}"
    capacity = limit - len(header.encode())
    remaining = capacity
    rows = [header]
    locations: set[tuple[str, int]] = set()
    for hunk in file.hunks:
        rendered = [line.render() for line in hunk.lines]
        sizes = [1 + len(row.encode()) for row in rendered]  # Include preceding newlines.
        # Move a whole hunk to a fresh chunk if that avoids splitting it.
        if remaining < sum(sizes) <= capacity:
            remaining = 0
        for line, row, size in zip(hunk.lines, rendered, sizes, strict=True):
            if size > capacity:
                raise DiffTooLargeError(
                    "A rendered line and its file header exceed the chunk limit"
                )
            if size > remaining:
                yield DiffChunk("\n".join(rows), frozenset(locations))
                rows = [header]
                locations.clear()
                remaining = capacity
            rows.append(row)
            if line.kind == "+" and line.target_line is not None:
                locations.add((file.path, line.target_line))
            remaining -= size
    yield DiffChunk("\n".join(rows), frozenset(locations))


def split_diff(diff: ParsedDiff, *, max_chunk_bytes: int) -> tuple[DiffChunk, ...]:
    """Pack whole files first and split oversized files by hunk, then by line.

    The complete plan is built before any provider call. The byte limit applies
    to the UTF-8 prompt fragment, including all headers, numbers and separators.

    Raises:
        DiffTooLargeError: A single line cannot fit with its file header.
    """
    chunks: list[DiffChunk] = []
    texts: list[str] = []
    locations: set[tuple[str, int]] = set()
    used = 0
    for file in diff.files:
        for part in _file_parts(file, max_chunk_bytes):
            size = len(part.text.encode())
            if texts and used + 1 + size > max_chunk_bytes:
                chunks.append(DiffChunk("\n".join(texts), frozenset(locations)))
                texts.clear()
                locations.clear()
                used = 0
            used += size + bool(texts)
            texts.append(part.text)
            locations.update(part.added_lines)
    if texts:
        chunks.append(DiffChunk("\n".join(texts), frozenset(locations)))
    return tuple(chunks)
