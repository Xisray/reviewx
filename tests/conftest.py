"""Shared pytest fixtures."""

import pytest


@pytest.fixture
def anyio_backend() -> str:
    """Run async tests on the same backend as the service."""
    return "asyncio"
