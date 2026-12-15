"""Single-attempt HTTP transport shared by the LLM adapters."""

from typing import ClassVar

import httpx
from pydantic import SecretStr

from reviewx.application.ports import (
    ProviderAuthError,
    ProviderRateLimitError,
    ProviderRequestError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)


class ProviderHTTP:
    """Use a shared connection pool without persisting user credentials."""

    endpoint: ClassVar[str]

    def __init__(self, client: httpx.AsyncClient) -> None:
        """Borrow the application-owned client and its configured timeout."""
        self._client = client

    def _headers(self, key: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {key}"}

    def _check_status(self, response: httpx.Response) -> None:
        match response.status_code:
            case 401 | 403:
                raise ProviderAuthError
            case 429:
                raise ProviderRateLimitError
            case 408 | 504:
                raise ProviderTimeoutError
            case status if status >= 500:
                raise ProviderUnavailableError
            case status if not 200 <= status < 300:
                raise ProviderRequestError

    async def _post(self, payload: dict[str, object], api_key: SecretStr) -> object:
        key = api_key.get_secret_value()
        if not key or not key.isascii() or not key.isprintable() or " " in key:
            raise ProviderAuthError
        try:
            response = await self._client.post(
                self.endpoint, headers=self._headers(key), json=payload, follow_redirects=False
            )
        except httpx.TimeoutException:
            raise ProviderTimeoutError from None
        except httpx.RequestError:
            raise ProviderUnavailableError from None
        self._check_status(response)
        try:
            return response.json()
        except (ValueError, RecursionError):
            raise ProviderUnavailableError from None
