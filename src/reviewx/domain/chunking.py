"""Split rendered Python changes without losing line addresses."""

from collections.abc import Iterable, Iterator, Set
from dataclasses import dataclass, field
from itertools import count

from reviewx.domain.diff import DiffFile, DiffHunk, DiffTooLargeError, ParsedDiff
from reviewx.domain.models import ReviewComment


@dataclass(frozen=True, slots=True, eq=False)
class _AddedLines(Set[tuple[str, int]]):
    """Index target lines by prefix without allocating a tuple per address."""

    path: str
    first: int
    prefixes: str

    def __contains__(self, value: object) -> bool:
        return (
            isinstance(value, tuple)
            and len(value) == 2
            and value[0] == self.path
            and isinstance(value[1], int)
            and 0 <= value[1] - self.first < len(self.prefixes)
            and self.prefixes[value[1] - self.first] == "+"
        )

    def __iter__(self) -> Iterator[tuple[str, int]]:
        return ((self.path, n) for n, kind in enumerate(self.prefixes, self.first) if kind == "+")

    @classmethod
    def _from_iterable[T](cls, values: Iterable[T]) -> frozenset[T]:
        return frozenset(values)

    def __len__(self) -> int:
        return self.prefixes.count("+")


@dataclass(frozen=True, slots=True)
class DiffChunk:
    """One prompt fragment and the exact locations it can receive comments on."""

    text: str = field(repr=False)
    added_lines: Set[tuple[str, int]] = field(repr=False)

    def filter_comments(self, comments: Iterable[ReviewComment]) -> tuple[ReviewComment, ...]:
        """Retain only findings on additions in this fragment, in response order."""
        return tuple(c for c in comments if (c.file, c.line) in self.added_lines)


def _render_body(hunk: DiffHunk) -> bytes:
    # Batch the rendered rows to bound temporary string allocations.
    numbers = count(hunk.target_start)
    batch = 2048
    return b"\n".join(
        "\n".join(
            [
                "      | " + row if row[0] == "-" else f"{str(next(numbers)).rjust(5)} | {row}"
                for row in hunk.rows[offset : offset + batch]
            ]
        ).encode()
        for offset in range(0, len(hunk.rows), batch)
    )


def _indexed_parts(path: str, hunk: DiffHunk, kinds: str, limit: int) -> Iterator[DiffChunk]:
    """Split at newline bytes, which cannot occur inside UTF-8 characters."""
    header = f"### FILE: {path}\n"
    capacity = limit - len(header.encode())
    if capacity <= 0:
        raise DiffTooLargeError("File header exceeds the chunk limit")
    body = _render_body(hunk)
    number = hunk.target_start
    offset = 0
    start = 0
    while start < len(body):
        end = len(body)
        if end - start > capacity:
            end = body.rfind(b"\n", start, start + capacity + 1)
            if end < 0:
                raise DiffTooLargeError("A rendered line exceeds the chunk limit")
        stop = offset + body.count(b"\n", start, end) + 1
        prefixes = kinds[offset:stop].replace("-", "")
        yield DiffChunk(header + body[start:end].decode(), _AddedLines(path, number, prefixes))
        number += len(prefixes)
        offset = stop
        start = end + 1


def _file_parts(file: DiffFile, limit: int) -> Iterator[DiffChunk]:
    if len(file.hunks) == 1 and file.hunks[0].kinds is not None:
        yield from _indexed_parts(file.path, file.hunks[0], file.hunks[0].kinds, limit)
        return
    header = f"### FILE: {file.path}"
    capacity = limit - len(header.encode())
    remaining = capacity
    rows = [header]
    locations: set[tuple[str, int]] = set()
    for hunk in file.hunks:
        rendered = [
            (
                number if row.startswith("+") else None,
                ("     " if number is None else str(number).rjust(5)) + " | " + row,
            )
            for _, number, row in hunk.numbered_rows()
        ]
        sizes = [1 + len(row.encode()) for _, row in rendered]
        # Move a whole hunk to a fresh chunk if that avoids splitting it.
        if remaining < sum(sizes) <= capacity:
            remaining = 0
        for (number, row), size in zip(rendered, sizes, strict=True):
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
            if number is not None:
                locations.add((file.path, number))
            remaining -= size
    yield DiffChunk("\n".join(rows), frozenset(locations))


def split_diff(diff: ParsedDiff, *, max_chunk_bytes: int) -> tuple[DiffChunk, ...]:
    """Pack whole files first and split oversized files by hunk, then by line.

    The complete plan is built before any provider call. The byte limit applies
    to the UTF-8 prompt fragment, including all headers, numbers and separators.

    Raises:
        DiffTooLargeError: A single line cannot fit with its file header.
    """
    if len(diff.files) == 1:
        return tuple(_file_parts(diff.files[0], max_chunk_bytes))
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
