"""FastAPI application factory."""

from fastapi import FastAPI

from reviewx.api.routes import router
from reviewx.config import Settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create a ReviewX application with its HTTP routes."""
    app = FastAPI(title="ReviewX")
    app.state.settings = settings if settings is not None else Settings()
    app.include_router(router)
    return app
