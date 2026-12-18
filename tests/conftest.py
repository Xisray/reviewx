"""Shared pytest fixtures."""

import os

import pytest


@pytest.fixture
def anyio_backend() -> str:
    """Run async tests on the same backend as the service."""
    return "asyncio"


@pytest.fixture(autouse=True)
def isolate_telemetry(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never use the developer's collector, credentials or sampling policy in tests."""
    for name in list(os.environ):
        if name.startswith("OTEL_"):
            monkeypatch.delenv(name)
