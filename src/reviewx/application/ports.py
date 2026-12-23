"""Provider-independent contract for a single LLM call."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

from pydantic import SecretStr


@dataclass(frozen=True, slots=True)
class Message:
    """One conversation turn with content omitted from diagnostic output."""

    role: Literal["system", "user", "assistant"]
    content: str = field(repr=False)


class ProviderError(Exception):
    """Provider failure without raw request or response data."""

    def __init__(self) -> None:
        """Expose only the exception type to callers."""
        super().__init__()


class ProviderAuthError(ProviderError):
    """The provider rejected the credentials."""


class ProviderRequestError(ProviderError):
    """The provider rejected the request for a non-transient reason."""


class TransientProviderError(ProviderError):
    """A temporary failure eligible for a retry with unchanged messages."""


class ProviderRateLimitError(TransientProviderError):
    """The provider rate limit was reached."""


class ProviderTimeoutError(TransientProviderError):
    """A single provider call timed out."""


class ProviderUnavailableError(TransientProviderError):
    """The provider failed or could not be reached."""


class LLMResponseError(Exception):
    """The model failed to produce a valid review within the attempt budget."""


class LLMProvider(Protocol):
    """Interface implemented by each asynchronous provider adapter."""

    async def complete(self, messages: Sequence[Message], *, model: str, api_key: SecretStr) -> str:
        """Return the raw text of a single model response.

        Args:
            messages: Ordered turns including the initial system instructions.
            model: Model identifier supplied by the caller.
            api_key: Request-scoped credential, never stored by the adapter.

        Raises:
            ProviderError: The provider call failed. The service owns retries.
        """
        ...
