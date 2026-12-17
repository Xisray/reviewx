"""FastAPI dependencies for application services."""

from typing import Annotated

from fastapi import Depends, Request

from reviewx.application.review_service import ReviewService


async def get_review_service(request: Request) -> ReviewService:
    """Return the service created by this application's lifespan."""
    service: ReviewService = request.app.state.review_service
    return service


type ReviewServiceDep = Annotated[ReviewService, Depends(get_review_service)]
