"""Insert review notes into a human-readable copy of the input patch."""

from collections.abc import Iterable

from reviewx.domain.diff import DiffHunk, ParsedDiff
from reviewx.domain.models import ReviewComment


def _notes(comment: ReviewComment) -> list[str]:
    message = " ".join(comment.message.splitlines())
    prefix = f"#REVIEW [{comment.severity.value.upper()}][{comment.category.value}]"
    notes = [f"{prefix} {message}"]
    if comment.suggestion:
        notes.append("#REVIEW suggestion: " + " ".join(comment.suggestion.splitlines()))
    return notes


def _hunk_notes(hunk: DiffHunk, targets: dict[int, list[str]]) -> dict[int, list[str]]:
    if hunk.kinds is not None:
        if "-" in hunk.kinds:
            notes = {}
            number = hunk.target_start
            for position, kind in enumerate(hunk.kinds, hunk.first_line):
                if kind == "+" and number in targets:
                    notes[position] = targets[number]
                number += kind != "-"
            return notes
        return {
            hunk.first_line + (number - hunk.target_start): messages
            for number, messages in targets.items()
            if 0 <= number - hunk.target_start < len(hunk.rows)
            and hunk.kinds[number - hunk.target_start] == "+"
        }
    return {
        position: targets[number]
        for position, number, row in hunk.numbered_rows()
        if number is not None and row.startswith("+") and number in targets
    }


def _positions(diff: ParsedDiff, comments: Iterable[ReviewComment]) -> dict[int, list[str]]:
    by_file: dict[str, dict[int, list[str]]] = {}
    for comment in comments:
        targets = by_file.setdefault(comment.file, {})
        targets.setdefault(comment.line, []).extend(_notes(comment))
    notes: dict[int, list[str]] = {}
    for file in diff.files:
        if file.path not in by_file:
            continue
        targets = by_file[file.path]
        for hunk in file.hunks:
            notes.update(_hunk_notes(hunk, targets))
    return notes


def annotate_diff(diff: ParsedDiff, comments: Iterable[ReviewComment]) -> str:
    """Append notes to added lines, preserving original content and line endings."""
    notes = _positions(diff, comments)
    if not notes:
        return diff.original
    rows = diff.original.split("\n")
    for number, messages in notes.items():
        index = number - 1
        # The preceding line determines the ending for an unterminated final row.
        terminated = number < len(rows)
        reference = rows[index] if terminated else rows[index - 1]
        ending = "\r\n" if reference.endswith("\r") else "\n"
        row = rows[index].removesuffix("\r") if terminated else rows[index]
        rows[index] = row + ending + ending.join(messages)
        if terminated and ending == "\r\n":
            rows[index] += "\r"
    return "\n".join(rows)
