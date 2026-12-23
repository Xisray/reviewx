"""Translate application failures into safe and consistent HTTP responses."""

from typing import NamedTuple

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from reviewx.api.schemas import ErrorDetail, ErrorResponse
from reviewx.application.ports import (
    LLMResponseError,
    ProviderAuthError,
    ProviderRateLimitError,
    ProviderRequestError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from reviewx.domain.diff import DiffTooLargeError, InvalidDiffError


class _Error(NamedTuple):
    status: int
    code: str
    message: str


_ERRORS: dict[type[Exception], _Error] = {
    RequestValidationError: _Error(422, "validation_error", "Invalid request body."),
    InvalidDiffError: _Error(400, "invalid_diff", "Expected a unified diff with Python changes."),
    DiffTooLargeError: _Error(
        413, "diff_too_large", "Diff or rendered line exceeds the size limit."
    ),
    ProviderAuthError: _Error(401, "llm_auth_failed", "The provider rejected the API key."),
    ProviderRateLimitError: _Error(429, "llm_rate_limited", "Provider rate limit reached."),
    ProviderTimeoutError: _Error(504, "llm_timeout", "Provider or review deadline exceeded."),
    ProviderUnavailableError: _Error(502, "llm_unavailable", "The provider is unavailable."),
    ProviderRequestError: _Error(502, "llm_request_rejected", "The provider rejected the request."),
    LLMResponseError: _Error(502, "llm_invalid_response", "The model returned an invalid review."),
    Exception: _Error(500, "internal_error", "Internal server error."),
}


def review_error_responses() -> dict[int | str, dict[str, object]]:
    """Document each status once, including all distinct upstream errors."""
    statuses = sorted({error.status for error in _ERRORS.values()})
    return {
        status: {
            "model": ErrorResponse,
            "description": " / ".join(e.code for e in _ERRORS.values() if e.status == status),
        }
        for status in statuses
    }


async def _handle_error(request: Request, exc: Exception) -> JSONResponse:
    # Never serialize validation inputs, exception text or provider response bodies.
    headers = None
    if isinstance(exc, HTTPException):
        headers = exc.headers
        error = {
            404: _Error(404, "not_found", "Endpoint not found."),
            405: _Error(405, "method_not_allowed", "Method not allowed."),
        }.get(exc.status_code, _Error(exc.status_code, "http_error", "HTTP request failed."))
    else:
        error = next(_ERRORS[cls] for cls in type(exc).__mro__ if cls in _ERRORS)
    # Starlette generates unhandled 500 responses outside user middleware.
    if error.status == 500:
        headers = {"X-Request-ID": request.state.request_id}
    body = ErrorResponse(error=ErrorDetail(code=error.code, message=error.message))
    return JSONResponse(body.model_dump(), status_code=error.status, headers=headers)


def register_error_handlers(app: FastAPI) -> None:
    """Register application, request validation and routing error handlers."""
    for error_type in _ERRORS:
        app.add_exception_handler(error_type, _handle_error)
    app.add_exception_handler(HTTPException, _handle_error)
