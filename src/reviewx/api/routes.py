"""Public HTTP endpoints."""

from fastapi import APIRouter

from reviewx.api.deps import ReviewServiceDep
from reviewx.api.errors import review_error_responses
from reviewx.api.schemas import ReviewRequest, ReviewResponse
from reviewx.domain.models import ReviewResult

router = APIRouter()


@router.get("/health")
async def health() -> dict[str, str]:
    """Report service liveness without contacting external providers."""
    return {"status": "ok"}


@router.post("/api/review", response_model=ReviewResponse, responses=review_error_responses())
async def review(payload: ReviewRequest, service: ReviewServiceDep) -> ReviewResult:
    """Review Python changes with the selected LLM using a request-scoped key."""
    return await service.review(payload)
