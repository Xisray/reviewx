"""FastAPI application factory."""

from fastapi import FastAPI

from reviewx.api.routes import router


def create_app() -> FastAPI:
    """Create a ReviewX application with its HTTP routes."""
    app = FastAPI(title="ReviewX")
    app.include_router(router)
    return app
