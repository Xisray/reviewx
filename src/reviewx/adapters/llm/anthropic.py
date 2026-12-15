"""Anthropic Messages API adapter."""

from collections.abc import Sequence
from typing import override

from pydantic import SecretStr

from reviewx.adapters.llm.transport import ProviderHTTP
from reviewx.application.ports import Message, ProviderUnavailableError


class AnthropicProvider(ProviderHTTP):
    """Send system instructions separately from the conversation."""

    endpoint = "https://api.anthropic.com/v1/messages"

    @override
    def _headers(self, key: str) -> dict[str, str]:
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}

    async def complete(self, messages: Sequence[Message], *, model: str, api_key: SecretStr) -> str:
        """Return the concatenated text blocks, excluding reasoning and tool data."""
        response = await self._post(
            {
                "model": model,
                "max_tokens": 4096,
                "system": "\n\n".join(m.content for m in messages if m.role == "system"),
                "messages": [
                    {"role": m.role, "content": m.content} for m in messages if m.role != "system"
                ],
            },
            api_key,
        )
        match response:
            case {"content": list(blocks)}:
                parts: list[str] = []
                for block in blocks:
                    match block:
                        case {"type": "text", "text": str(text)}:
                            parts.append(text)
                        case {"type": "text"}:
                            raise ProviderUnavailableError
                if parts:
                    return "".join(parts)
        raise ProviderUnavailableError
