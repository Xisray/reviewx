"""Measure NFR-4 end to end on deterministic 500,000-byte unified diffs."""

import logging
import platform
from statistics import median
from time import perf_counter_ns

from reviewx.domain.annotate import annotate_diff
from reviewx.domain.chunking import split_diff
from reviewx.domain.diff import parse_diff
from reviewx.domain.models import Category, ReviewComment, Severity
from reviewx.domain.risk import RiskWeights, calculate_risk

SIZE = 500_000
RUNS = 7
WEIGHTS = RiskWeights()


def _case(count: int, case: str) -> tuple[str, tuple[ReviewComment, ...]]:
    mixed = case != "added"
    old = f"1,{count}" if mixed else "0,0"
    header = f"--- {'a/app.py' if mixed else '/dev/null'}\n+++ b/app.py\n@@ -{old} +1,{count} @@"
    if case == "files":
        header = "--- a/app.py\n+++ b/app.py\n@@ -0,0 +1,290 @@"
        body = "+value = 1234567\n" * 290
        for i in range(1, count):
            body += header.replace("app.py", f"app{i}.py") + "\n" + "+value = 1234567\n" * 290
    elif case == "alternating":
        body = "-\n+\n" * count
    elif mixed:
        body = " context = 1\n-old = 2\n+new = 3\n" * (count // 2)
    else:
        width = (SIZE - len(header) - 1) // count
        body = ("+" + ("#" * (width - 2)) + "\n") * count
    padding = SIZE - len(header) - len(body) - 1
    text = header + " " * padding + "\n" + body
    assert len(text.encode()) == SIZE
    count = 290 if case == "files" else count
    comments = tuple(
        ReviewComment(
            file="app.py",
            line=line,
            severity=Severity.MEDIUM,
            category=Category.STYLE,
            message="Check",
            confidence=0.5,
        )
        for line in (2, count // 2, count)
    )
    return text, comments


def _measure(text: str, comments: tuple[ReviewComment, ...]) -> tuple[float, ...]:
    start = perf_counter_ns()
    diff = parse_diff(text, max_diff_bytes=SIZE)
    parsed = perf_counter_ns()
    chunks = split_diff(diff, max_chunk_bytes=32_000)
    split = perf_counter_ns()
    risk = calculate_risk(comments, WEIGHTS)
    annotated = annotate_diff(diff, comments)
    end = perf_counter_ns()
    assert risk > 0 and annotated.count("#REVIEW") == len(comments)
    assert all(len(chunk.text.encode()) <= 32_000 for chunk in chunks)
    assert sum(len(chunk.filter_comments(comments)) for chunk in chunks) == len(comments)
    return tuple(ns / 1e6 for ns in (parsed - start, split - parsed, end - split, end - start))


def main() -> None:
    """Report per-stage medians and the slowest observed total, in milliseconds."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.info("Python %s, %d bytes, %d runs (ms)", platform.python_version(), SIZE, RUNS)
    logging.info("case                 parse    split    finish   median     max")
    for case, count in [
        ("added", 6248),
        ("added", 24996),
        ("added", 249950),
        ("mixed", 31240),
        ("alternating", 124980),
        ("files", 100),
    ]:
        text, comments = _case(count, case)
        _measure(text, comments)
        samples = [_measure(text, comments) for _ in range(RUNS)]
        values = [median(column) for column in zip(*samples, strict=True)]
        values.append(max(row[-1] for row in samples))
        label = f"{case} {count}"
        logging.info("%-18s %s", label, " ".join(f"{v:8.2f}" for v in values))


if __name__ == "__main__":
    main()
