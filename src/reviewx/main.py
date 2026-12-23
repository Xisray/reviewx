"""FastAPI application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, nullcontext

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from reviewx.adapters.llm.factory import provider_factory
from reviewx.api.errors import register_error_handlers
from reviewx.api.middleware import RequestTelemetry
from reviewx.api.routes import router
from reviewx.application.review_service import ReviewService
from reviewx.config import Settings
from reviewx.logging_setup import configure_logging
from reviewx.telemetry import LOCAL_TELEMETRY, Telemetry, otlp_telemetry


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    configure_logging(settings.log_level)
    supplied: Telemetry | None = app.state.supplied_telemetry
    instrumentation = nullcontext(supplied) if supplied is not None else otlp_telemetry()
    with instrumentation as telemetry:
        app.state.telemetry = telemetry
        async with httpx.AsyncClient(timeout=settings.llm_timeout_seconds) as client:
            app.state.get_provider = provider_factory(client)
            app.state.review_service = ReviewService(app.state.get_provider, settings, telemetry)
            yield


def create_app(settings: Settings | None = None, *, telemetry: Telemetry | None = None) -> FastAPI:
    """Create a ReviewX application with its HTTP routes."""
    app = FastAPI(title="ReviewX", lifespan=_lifespan)
    app.state.settings = settings if settings is not None else Settings()
    app.state.supplied_telemetry = telemetry
    app.state.telemetry = telemetry or LOCAL_TELEMETRY
    app.add_middleware(RequestTelemetry)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=app.state.settings.cors_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
        expose_headers=["X-Request-ID"],
    )
    register_error_handlers(app)
    app.include_router(router)
    return app
