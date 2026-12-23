"""Bind the provider registry to the application's HTTP client."""

from collections.abc import Callable

import httpx

from reviewx.adapters.llm.anthropic import AnthropicProvider
from reviewx.adapters.llm.gemini import GeminiProvider
from reviewx.adapters.llm.openai import OpenAIProvider
from reviewx.application.ports import LLMProvider
from reviewx.domain.models import ProviderName

_PROVIDERS: dict[ProviderName, Callable[[httpx.AsyncClient], LLMProvider]] = {
    ProviderName.OPENAI: OpenAIProvider,
    ProviderName.GEMINI: GeminiProvider,
    ProviderName.ANTHROPIC: AnthropicProvider,
}


def provider_factory(client: httpx.AsyncClient) -> Callable[[ProviderName], LLMProvider]:
    """Create one reusable adapter per provider for the lifetime of the client."""
    providers = {name: adapter(client) for name, adapter in _PROVIDERS.items()}
    return providers.__getitem__
