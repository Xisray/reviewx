"""Google Gemini via Google's OpenAI-compatible endpoint."""

from typing import override

import httpx

from reviewx.adapters.llm.openai import ChatCompletionsProvider
from reviewx.application.ports import ProviderAuthError


class GeminiProvider(ChatCompletionsProvider):
    """Use the Gemini API key only with Google's endpoint."""

    endpoint = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"

    @override
    def _check_status(self, response: httpx.Response) -> None:
        if response.status_code == 400:
            try:
                body = response.json()
            except (ValueError, RecursionError):
                body = None
            match body:
                case {"error": {"details": list(details)}} if any(
                    isinstance(item, dict) and item.get("reason") == "API_KEY_INVALID"
                    for item in details
                ):
                    raise ProviderAuthError
        super()._check_status(response)
