"""Liveness endpoint contract."""

import pytest
from httpx import ASGITransport, AsyncClient

from reviewx.main import create_app


@pytest.mark.anyio
async def test_health() -> None:
    """Return the expected status without provider credentials."""
    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
