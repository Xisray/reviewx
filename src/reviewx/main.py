"""FastAPI application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from reviewx.adapters.llm.factory import provider_factory
from reviewx.api.errors import register_error_handlers
from reviewx.api.routes import router
from reviewx.application.review_service import ReviewService
from reviewx.config import Settings


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    async with httpx.AsyncClient(timeout=settings.llm_timeout_seconds) as client:
        app.state.get_provider = provider_factory(client)
        app.state.review_service = ReviewService(app.state.get_provider, settings)
        yield


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create a ReviewX application with its HTTP routes."""
    app = FastAPI(title="ReviewX", lifespan=_lifespan)
    app.state.settings = settings if settings is not None else Settings()
    register_error_handlers(app)
    app.include_router(router)
    return app
