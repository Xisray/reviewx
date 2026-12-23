"""Correlate allowlisted ReviewX log fields across asynchronous workers."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

_logger = logging.getLogger("reviewx")


@dataclass(slots=True)
class RequestLog:
    """Counters shared only by tasks of the current HTTP request."""

    request_id: str
    trace_id: str
    provider: str = "-"
    attempts: int = 0


_current: ContextVar[RequestLog | None] = ContextVar("reviewx_request", default=None)


def configure_logging(level: str) -> None:
    """Configure only ReviewX, respecting existing host logging handlers."""
    _logger.setLevel(level)
    if not _logger.hasHandlers():
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        _logger.addHandler(handler)


@contextmanager
def request_log(request_id: str, trace_id: str) -> Iterator[None]:
    """Bind identifiers to this request and restore the caller's context on exit."""
    token = _current.set(RequestLog(request_id, trace_id))
    try:
        yield
    finally:
        _current.reset(token)


def count_call(provider: str) -> None:
    """Count a provider invocation, including retries, in the request summary."""
    context = _current.get()
    if context is not None:
        context.provider = provider
        context.attempts += 1


def log_operation(name: str, duration: float, *, status: int | None = None) -> None:
    """Log static operation names and numeric results without exception details."""
    context = _current.get()
    if context is None:
        return
    level = logging.DEBUG if status is None else logging.INFO
    if status is not None and status >= 400:
        level = logging.ERROR if status >= 500 else logging.WARNING
    _logger.log(
        level,
        "%s request_id=%s trace_id=%s provider=%s attempts=%d duration_ms=%.2f status=%s",
        name,
        context.request_id,
        context.trace_id,
        context.provider,
        context.attempts,
        duration * 1000,
        status or "-",
        extra={"request_id": context.request_id, "trace_id": context.trace_id},
    )
