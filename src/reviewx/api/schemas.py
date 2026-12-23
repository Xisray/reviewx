"""Public HTTP contracts sharing validation rules with the application."""

from pydantic import BaseModel, Field

from reviewx.domain.models import ReviewCommand, ReviewResult, Score


class ReviewRequest(ReviewCommand):
    """Unified diff and credentials for a single Python review."""


class ReviewResponse(ReviewResult):
    """Findings, annotated patch and aggregate review statistics."""

    risk_score: Score = Field(
        description="Heuristic risk score derived from severity and confidence."
    )


class ErrorDetail(BaseModel):
    """Stable machine-readable code and public message."""

    code: str
    message: str


class ErrorResponse(BaseModel):
    """Common error envelope for all HTTP endpoints."""

    error: ErrorDetail
