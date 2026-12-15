"""Chat Completions protocol and OpenAI endpoint."""

from collections.abc import Sequence

from pydantic import SecretStr

from reviewx.adapters.llm.transport import ProviderHTTP
from reviewx.application.ports import Message, ProviderUnavailableError


class ChatCompletionsProvider(ProviderHTTP):
    """Shared request and response format for compatible providers."""

    async def complete(self, messages: Sequence[Message], *, model: str, api_key: SecretStr) -> str:
        """Return the first choice's text for subsequent review validation."""
        response = await self._post(
            {
                "model": model,
                "messages": [{"role": m.role, "content": m.content} for m in messages],
                "response_format": {"type": "json_object"},
            },
            api_key,
        )
        match response:
            case {"choices": [{"message": {"content": str(text)}}, *_]}:
                return text
            case _:
                raise ProviderUnavailableError


class OpenAIProvider(ChatCompletionsProvider):
    """GPT models via the OpenAI API."""

    endpoint = "https://api.openai.com/v1/chat/completions"
