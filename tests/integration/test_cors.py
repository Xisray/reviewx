"""Browser CORS behavior for the local demo and configured origins."""

import httpx
import pytest

from reviewx.config import Settings
from reviewx.main import create_app

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("origin", ["http://localhost:5500", "http://127.0.0.1:5500"])
async def test_local_preflight(origin: str) -> None:
    """Allow the JSON POST preflight from the demo server."""
    app = create_app(Settings())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.options(
            "/api/review",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert "POST" in response.headers["access-control-allow-methods"]
    assert "content-type" in response.headers["access-control-allow-headers"].lower()


async def test_cors_on_validation_error() -> None:
    """Let the browser read API errors and the request ID header."""
    app = create_app(Settings())
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        response = await client.post(
            "/api/review", json={}, headers={"Origin": "http://localhost:5500"}
        )
    assert response.status_code == 422
    assert response.headers["access-control-allow-origin"] == "http://localhost:5500"
    assert "x-request-id" in response.headers["access-control-expose-headers"].lower()


@pytest.mark.parametrize("origin", ["null", "https://example.org", "http://localhost:5501"])
async def test_untrusted_preflight(origin: str) -> None:
    """Reject origins outside the configured list, including file URLs."""
    app = create_app(Settings())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.options(
            "/api/review", headers={"Origin": origin, "Access-Control-Request-Method": "POST"}
        )
    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


async def test_configured_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Read an explicitly configured origin from the environment."""
    monkeypatch.setenv("REVIEW_CORS_ORIGINS", '["https://demo.example"]')
    app = create_app(Settings())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get("/health", headers={"Origin": "https://demo.example"})
    assert response.headers["access-control-allow-origin"] == "https://demo.example"
