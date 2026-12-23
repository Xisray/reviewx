"""Provider calls intercepted at the HTTP boundary without real credentials."""

import json
from collections.abc import AsyncIterator, Callable
from typing import Final

import httpx
import pytest
import respx
from pydantic import SecretStr

from reviewx.adapters.llm.factory import provider_factory
from reviewx.application.ports import (
    LLMProvider,
    Message,
    ProviderAuthError,
    ProviderError,
    ProviderRateLimitError,
    ProviderRequestError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from reviewx.application.review_service import ReviewService
from reviewx.config import Settings
from reviewx.domain.models import ProviderName, ReviewCommand
from reviewx.main import create_app

pytestmark = pytest.mark.anyio
OPENAI = ProviderName.OPENAI
GEMINI = ProviderName.GEMINI
ANTHROPIC = ProviderName.ANTHROPIC
URLS: Final = {
    OPENAI: "https://api.openai.com/v1/chat/completions",
    GEMINI: "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    ANTHROPIC: "https://api.anthropic.com/v1/messages",
}
MESSAGES = (
    Message("system", "Review as JSON"),
    Message("user", "private diff"),
    Message("assistant", "broken"),
    Message("user", "Correct JSON"),
)
HISTORY = [
    {"role": "user", "content": "private diff"},
    {"role": "assistant", "content": "broken"},
    {"role": "user", "content": "Correct JSON"},
]
KEY = SecretStr("fake-private-key")
type Factory = Callable[[ProviderName], LLMProvider]


@pytest.fixture
async def factory() -> AsyncIterator[Factory]:
    """Exercise all providers using the same client, even with redirects enabled."""
    async with httpx.AsyncClient(follow_redirects=True, trust_env=False) as client:
        yield provider_factory(client)


@pytest.mark.parametrize("name", [OPENAI, GEMINI])
async def test_chat_completions(
    name: ProviderName, factory: Factory, respx_mock: respx.MockRouter
) -> None:
    """Pass raw model output through unchanged and scope the key to one call."""
    route = respx_mock.post(URLS[name]).respond(
        json={"choices": [{"message": {"content": "invalid JSON"}}]}
    )
    adapter = factory(name)
    for key in ("first-key", "second-key"):
        result = await adapter.complete(MESSAGES, model="test-model", api_key=SecretStr(key))
        assert result == "invalid JSON"
        request = route.calls.last.request
        assert request.headers["authorization"] == f"Bearer {key}"
        assert "x-api-key" not in request.headers
        assert key not in str(request.url)
        assert json.loads(request.content) == {
            "model": "test-model",
            "messages": [{"role": "system", "content": "Review as JSON"}, *HISTORY],
            "response_format": {"type": "json_object"},
        }
    assert route.call_count == 2


async def test_anthropic(factory: Factory, respx_mock: respx.MockRouter) -> None:
    """Use a separate system field and join only text content blocks."""
    route = respx_mock.post(URLS[ANTHROPIC]).respond(
        json={
            "content": [
                {"type": "thinking", "thinking": "ignored"},
                {"type": "text", "text": '{"comments":'},
                {"type": "text", "text": "[]}"},
            ]
        }
    )
    result = await factory(ANTHROPIC).complete(MESSAGES, model="claude-test", api_key=KEY)
    assert result == '{"comments":[]}'
    request = route.calls.last.request
    assert request.headers["x-api-key"] == KEY.get_secret_value()
    assert request.headers["anthropic-version"] == "2023-06-01"
    assert "authorization" not in request.headers
    assert json.loads(request.content) == {
        "model": "claude-test",
        "system": "Review as JSON",
        "messages": HISTORY,
        "max_tokens": 4096,
    }


@pytest.mark.parametrize("name", list(ProviderName))
@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, ProviderRequestError),
        (401, ProviderAuthError),
        (403, ProviderAuthError),
        (404, ProviderRequestError),
        (408, ProviderTimeoutError),
        (429, ProviderRateLimitError),
        (500, ProviderUnavailableError),
        (503, ProviderUnavailableError),
        (504, ProviderTimeoutError),
        (307, ProviderRequestError),
    ],
)
async def test_status(
    factory: Factory,
    respx_mock: respx.MockRouter,
    name: ProviderName,
    status: int,
    error: type[ProviderError],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Do not retry, follow redirects or propagate upstream error bodies."""
    caplog.set_level("DEBUG")
    route = respx_mock.post(URLS[name]).respond(
        status, headers={"Location": "https://example.org/"}, text=KEY.get_secret_value()
    )
    with pytest.raises(error) as failure:
        await factory(name).complete(MESSAGES, model="model", api_key=KEY)
    assert route.call_count == 1
    assert KEY.get_secret_value() not in repr(failure.value) + caplog.text
    assert "private diff" not in caplog.text


async def test_invalid_gemini_key(factory: Factory, respx_mock: respx.MockRouter) -> None:
    """Distinguish a structured Google key rejection from an invalid model."""
    respx_mock.post(URLS[GEMINI]).respond(
        400, json={"error": {"details": [{"reason": "API_KEY_INVALID"}]}}
    )
    with pytest.raises(ProviderAuthError):
        await factory(GEMINI).complete(MESSAGES, model="test", api_key=KEY)


@pytest.mark.parametrize(
    ("name", "body"),
    [
        (OPENAI, "not json"),
        (GEMINI, '{"choices":[]}'),
        (OPENAI, '{"choices":[{"message":{"content":null}}]}'),
        (ANTHROPIC, "{}"),
        (ANTHROPIC, '{"content":[]}'),
        (ANTHROPIC, '{"content":[{"type":"text","text":1}]}'),
    ],
)
async def test_bad_envelope(
    name: ProviderName, body: str, factory: Factory, respx_mock: respx.MockRouter
) -> None:
    """Reject malformed wire responses before review schema validation."""
    respx_mock.post(URLS[name]).respond(text=body)
    with pytest.raises(ProviderUnavailableError):
        await factory(name).complete(MESSAGES, model="test", api_key=KEY)


@pytest.mark.parametrize(
    ("cause", "error"),
    [(httpx.ReadTimeout, ProviderTimeoutError), (httpx.ConnectError, ProviderUnavailableError)],
)
async def test_network_failure(
    cause: type[httpx.RequestError],
    error: type[ProviderError],
    factory: Factory,
    respx_mock: respx.MockRouter,
) -> None:
    """Translate transport failures to application errors."""
    respx_mock.post(URLS[OPENAI]).mock(side_effect=cause("private diff"))
    with pytest.raises(error) as failure:
        await factory(OPENAI).complete(MESSAGES, model="test", api_key=KEY)
    assert "private diff" not in repr(failure.value)


@pytest.mark.parametrize("invalid", ["", "key\nheader: injected", "ключ", "two words"])
async def test_invalid_header(invalid: str, factory: Factory, respx_mock: respx.MockRouter) -> None:
    """Reject invalid credentials before building the HTTP request."""
    with pytest.raises(ProviderAuthError):
        await factory(GEMINI).complete(MESSAGES, model="test", api_key=SecretStr(invalid))
    assert not respx_mock.calls


async def test_app_lifespan(respx_mock: respx.MockRouter) -> None:
    """Use the configured timeout and release the pool on shutdown."""
    route = respx_mock.post(URLS[GEMINI]).respond(
        json={"choices": [{"message": {"content": '{"comments":[]}'}}]}
    )
    app = create_app(Settings(llm_timeout_seconds=12.5))
    async with app.router.lifespan_context(app):
        get_provider: Factory = app.state.get_provider
        provider = get_provider(GEMINI)
        assert provider is get_provider(GEMINI)
        await provider.complete(MESSAGES, model="test", api_key=KEY)
        assert route.calls.last.request.extensions["timeout"]["read"] == 12.5
    with pytest.raises(RuntimeError, match="closed"):
        await provider.complete(MESSAGES, model="test", api_key=KEY)


@pytest.mark.parametrize("name", list(ProviderName))
async def test_review_with_correction(name: ProviderName, respx_mock: respx.MockRouter) -> None:
    """Use the live app factory with a malformed model reply followed by a valid one."""
    diff = "--- /dev/null\n+++ b/app.py\n@@ -0,0 +1 @@\n+value = 1\n"
    command = ReviewCommand(diff=diff, provider=name, model="test-model", api_key=KEY)
    finding = {
        "file": "app.py",
        "line": 1,
        "category": "bug",
        "severity": "medium",
        "message": "Check value",
        "confidence": 0.8,
    }
    replies = ["{}", json.dumps({"comments": [finding]})]
    responses = [
        httpx.Response(
            200,
            json={"content": [{"type": "text", "text": text}]}
            if name == ANTHROPIC
            else {"choices": [{"message": {"content": text}}]},
        )
        for text in replies
    ]
    route = respx_mock.post(URLS[name]).mock(side_effect=responses)
    app = create_app(Settings(max_attempts=2))
    async with app.router.lifespan_context(app):
        service: ReviewService = app.state.review_service
        result = await service.review(command)
    assert route.call_count == result.meta.attempts == 2
    assert result.meta.provider == name
    assert result.annotated_diff == diff + "#REVIEW [MEDIUM][bug] Check value\n"
    assert result.risk_score == pytest.approx(0.12)
    initial, corrected = [json.loads(c.request.content) for c in route.calls]
    assert corrected["messages"][:-2] == initial["messages"]
    assert corrected["messages"][-2] == {"role": "assistant", "content": "{}"}
    assert "$.comments" in corrected["messages"][-1]["content"]
    assert KEY.get_secret_value() not in json.dumps(corrected)
