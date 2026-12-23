"""Structural provider contract and retry classification."""

from collections.abc import Sequence

import pytest
from pydantic import SecretStr

from reviewx.application.ports import (
    LLMProvider,
    LLMResponseError,
    Message,
    ProviderAuthError,
    ProviderError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    TransientProviderError,
)


class _FakeProvider:
    async def complete(self, messages: Sequence[Message], *, model: str, api_key: SecretStr) -> str:
        assert messages[0].role == "system"
        assert model == "test"
        assert api_key.get_secret_value() == "test-key"
        return '{"comments":[]}'


@pytest.mark.anyio
async def test_provider_contract() -> None:
    """Allow a structurally compatible adapter without base-class inheritance."""
    provider: LLMProvider = _FakeProvider()
    messages = (Message("system", "instructions"), Message("user", "private code"))
    assert "private code" not in repr(messages)
    result = await provider.complete(messages, model="test", api_key=SecretStr("test-key"))
    assert result == '{"comments":[]}'


@pytest.mark.parametrize(
    "error", [ProviderRateLimitError(), ProviderTimeoutError(), ProviderUnavailableError()]
)
def test_transient_errors(error: ProviderError) -> None:
    """Classify temporary failures without inspecting HTTP status codes."""
    assert isinstance(error, TransientProviderError)
    assert not error.args


def test_permanent_errors() -> None:
    """Distinguish rejected credentials from exhausted JSON correction attempts."""
    assert isinstance(ProviderAuthError(), ProviderError)
    assert not isinstance(ProviderAuthError(), TransientProviderError)
    assert not isinstance(LLMResponseError(), ProviderError)
