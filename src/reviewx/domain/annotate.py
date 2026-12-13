"""Insert review notes into a human-readable copy of the input patch."""

from collections import defaultdict
from collections.abc import Iterable
from io import StringIO

from reviewx.domain.diff import ParsedDiff
from reviewx.domain.models import ReviewComment


def _notes(comment: ReviewComment) -> list[str]:
    message = " ".join(comment.message.splitlines())
    prefix = f"#REVIEW [{comment.severity.value.upper()}][{comment.category.value}]"
    notes = [f"{prefix} {message}"]
    if comment.suggestion:
        notes.append("#REVIEW suggestion: " + " ".join(comment.suggestion.splitlines()))
    return notes


def annotate_diff(diff: ParsedDiff, comments: Iterable[ReviewComment]) -> str:
    """Append notes to added lines, preserving original content and line endings."""
    by_location: dict[tuple[str, int], list[str]] = defaultdict(list)
    for comment in comments:
        key = (comment.file, comment.line)
        if key in diff.added_lines:
            by_location[key].extend(_notes(comment))
    if not by_location:
        return diff.original

    notes = {
        line.diff_line: by_location[file.path, line.target_line]
        for file in diff.files
        for hunk in file.hunks
        for line in hunk.lines
        if line.kind == "+"
        and line.target_line is not None
        and (file.path, line.target_line) in by_location
    }
    output: list[str] = []
    ending = "\n"
    for number, row in enumerate(StringIO(diff.original), start=1):
        output.append(row)
        if row.endswith("\n"):
            ending = "\r\n" if row.endswith("\r\n") else "\n"
        if number in notes:
            block = ending.join(notes[number])
            output.append(block + ending if row.endswith("\n") else ending + block)
    return "".join(output)
