"""Review orchestration with scripted responses and controlled concurrency."""

import asyncio
import json
from collections.abc import Sequence
from unittest.mock import AsyncMock, call

import pytest
from pydantic import SecretStr

from reviewx.application.ports import (
    LLMResponseError,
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
from reviewx.domain.diff import DiffTooLargeError, InvalidDiffError
from reviewx.domain.models import ProviderName, ReviewCommand
from reviewx.domain.risk import RiskWeights

pytestmark = pytest.mark.anyio
EMPTY = '{"comments":[]}'
COMMAND = ReviewCommand(
    diff="--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,2 @@\n context\n-old\n+new\n",
    provider=ProviderName.GEMINI,
    model="test-model",
    api_key=SecretStr("test-key"),
)
MULTI = COMMAND.model_copy(
    update={"diff": "--- /dev/null\n+++ b/x.py\n@@ -0,0 +1,4 @@\n+a\n+b\n+c\n+d\n"}
)
LIMIT = len("### FILE: x.py\n    1 | +a")


def _finding(line: int, path: str = "x.py") -> dict[str, object]:
    return dict(
        file=path,
        line=line,
        severity="high",
        category="bug",
        confidence=0.5,
        message=f"Check {line}",
    )


class FakeProvider:
    """Consume a sequence of answers and failures while retaining the call history."""

    def __init__(self, *steps: str | ProviderError) -> None:
        """Prepare responses for one test."""
        self.steps = iter(steps)
        self.calls: list[Sequence[Message]] = []

    async def complete(self, messages: Sequence[Message], *, model: str, api_key: SecretStr) -> str:
        """Return the next response after checking credential and model forwarding."""
        assert model == COMMAND.model
        assert api_key == COMMAND.api_key
        self.calls.append(messages)
        step = next(self.steps)
        if isinstance(step, ProviderError):
            raise step
        return step


@pytest.fixture
def delay(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """Record backoff intervals without real waiting."""
    mock = AsyncMock()
    monkeypatch.setattr("reviewx.application.review_service.sleep", mock)
    return mock


async def test_success() -> None:
    """Score only accepted findings and report all rejected locations."""
    response = json.dumps(
        {"comments": [_finding(1), _finding(2), _finding(9), _finding(2, "a.py")]}
    )
    provider = FakeProvider(f" ```json\r\n{response}\r\n``` ")
    service = ReviewService(lambda _: provider, Settings(risk_weights=RiskWeights(high=0.4)))
    result = await service.review(COMMAND)
    assert [c.line for c in result.comments] == [2]
    assert result.annotated_diff == COMMAND.diff + "#REVIEW [HIGH][bug] Check 2\n"
    assert result.risk_score == pytest.approx(0.2)
    assert result.meta.model_dump(mode="json") == {
        "provider": "gemini",
        "model": "test-model",
        "chunks": 1,
        "attempts": 1,
        "dropped_comments": 3,
    }
    assert COMMAND.api_key.get_secret_value() not in result.model_dump_json()
    assert len(provider.calls) == 1


async def test_mixed_failures(delay: AsyncMock) -> None:
    """Use one transient budget across all rounds of JSON correction."""
    provider = FakeProvider(
        ProviderRateLimitError(), "invalid", ProviderTimeoutError(), "{}", EMPTY
    )
    result = await ReviewService(lambda _: provider, Settings()).review(COMMAND)
    assert delay.await_args_list == [call(1), call(2)]
    first, second, third, fourth, fifth = provider.calls
    assert first == second and third == fourth
    assert third[-2] == Message("assistant", "invalid")
    assert "Invalid JSON" in third[-1].content
    assert "$.comments" in fifth[-1].content
    assert [len(turns) for turns in provider.calls] == [2, 2, 4, 4, 6]
    assert result.meta.attempts == 5
    assert result.risk_score == 0
    assert result.annotated_diff == COMMAND.diff


@pytest.mark.parametrize(
    "reply",
    ["no JSON", '{"comments":null}', '{"comments": [1]}', "```json\n{}\n``` trailing", "[" * 5000],
)
async def test_invalid_response(reply: str, delay: AsyncMock) -> None:
    """Stop after the configured number of invalid answers without backoff."""
    provider = FakeProvider(reply, reply, EMPTY)
    with pytest.raises(LLMResponseError):
        await ReviewService(lambda _: provider, Settings(max_attempts=2)).review(COMMAND)
    assert len(provider.calls) == 2
    delay.assert_not_awaited()


@pytest.mark.parametrize("error", [ProviderAuthError(), ProviderRequestError()])
async def test_permanent_error(error: ProviderError, delay: AsyncMock) -> None:
    """Do not retry rejected credentials or unsupported model parameters."""
    provider = FakeProvider(error)
    with pytest.raises(type(error)):
        await ReviewService(lambda _: provider, Settings()).review(COMMAND)
    assert len(provider.calls) == 1
    delay.assert_not_awaited()


async def test_exhausted_transient_budget(delay: AsyncMock) -> None:
    """Preserve the final failure type after intervening invalid JSON."""
    provider = FakeProvider(ProviderTimeoutError(), "{}", ProviderUnavailableError())
    with pytest.raises(ProviderUnavailableError):
        await ReviewService(lambda _: provider, Settings(max_provider_retries=1)).review(COMMAND)
    delay.assert_awaited_once_with(1)
    assert len(provider.calls) == 3


@pytest.mark.parametrize(
    "diff, error", [("garbage", InvalidDiffError), (COMMAND.diff, DiffTooLargeError)]
)
async def test_preflight(diff: str, error: type[ValueError]) -> None:
    """Reject malformed input or oversized rendered lines before selecting a provider."""
    service = ReviewService(
        lambda _: pytest.fail("unexpected provider"), Settings(max_chunk_bytes=1)
    )
    with pytest.raises(error):
        await service.review(COMMAND.model_copy(update={"diff": diff}))


class ParallelProvider:
    """Hold the first call until a sibling completes or causes cancellation."""

    def __init__(self, *, fail: bool = False) -> None:
        """Set up a rendezvous for concurrent workers."""
        self.release = asyncio.Event()
        self.fail = fail
        self.active = self.peak = 0
        self.started: list[int] = []
        self.finished: list[int] = []

    async def complete(self, messages: Sequence[Message], *, model: str, api_key: SecretStr) -> str:
        """Respond out of order, including a finding from a different chunk."""
        number = int(messages[1].content.splitlines()[2].split("|")[0])
        self.started.append(number)
        self.active += 1
        self.peak = max(self.active, self.peak)
        try:
            if number == 1:
                await self.release.wait()
            elif self.fail:
                raise ProviderAuthError
            else:
                self.release.set()
            self.finished.append(number)
            return json.dumps({"comments": [_finding(number), _finding(number % 4 + 1)]})
        finally:
            self.active -= 1


async def test_concurrent_merge() -> None:
    """Maintain order and filter against each chunk despite out-of-order completion."""
    provider = ParallelProvider()
    settings = Settings(max_chunk_bytes=LIMIT, max_concurrency=2, request_deadline_seconds=2)
    result = await ReviewService(lambda _: provider, settings).review(MULTI)
    assert provider.peak == 2
    assert provider.finished[0] == 2
    assert [c.line for c in result.comments] == [1, 2, 3, 4]
    assert result.meta.chunks == result.meta.attempts == result.meta.dropped_comments == 4
    assert result.risk_score == pytest.approx(1 - (1 - 0.35 * 0.5) ** 4)
    assert result.annotated_diff.count("#REVIEW") == 4


async def test_cancel_siblings() -> None:
    """Cancel in-flight work and leave queued chunks unstarted on failure."""
    provider = ParallelProvider(fail=True)
    service = ReviewService(lambda _: provider, Settings(max_chunk_bytes=LIMIT, max_concurrency=2))
    with pytest.raises(ProviderAuthError):
        await service.review(MULTI)
    assert provider.started == [1, 2]
    assert not provider.finished and provider.active == 0


async def test_call_timeout(delay: AsyncMock) -> None:
    """Retry a timed-out single call, then join the cancelled operation."""
    provider = ParallelProvider()
    settings = Settings(
        llm_timeout_seconds=0.01, max_provider_retries=1, max_chunk_bytes=LIMIT, max_concurrency=1
    )
    with pytest.raises(ProviderTimeoutError):
        await ReviewService(lambda _: provider, settings).review(MULTI)
    assert provider.started == [1, 1]
    assert provider.active == 0
    delay.assert_awaited_once_with(1)


async def test_deadline_in_backoff() -> None:
    """The overall deadline also expires during exponential backoff."""
    provider = FakeProvider(ProviderRateLimitError(), EMPTY)
    with pytest.raises(ProviderTimeoutError):
        await ReviewService(lambda _: provider, Settings(request_deadline_seconds=0.02)).review(
            COMMAND
        )
    assert len(provider.calls) == 1


async def test_request_deadline_cancels_call(delay: AsyncMock) -> None:
    """Cancel the active call directly when the review expires before its call timeout."""
    provider = ParallelProvider()
    settings = Settings(max_concurrency=1, max_chunk_bytes=LIMIT, request_deadline_seconds=0.03)
    with pytest.raises(ProviderTimeoutError):
        await ReviewService(lambda _: provider, settings).review(MULTI)
    assert provider.started == [1]
    assert provider.active == 0
    delay.assert_not_awaited()


async def test_separate_chunk_budgets(delay: AsyncMock) -> None:
    """Reset retry counts and correction messages at each chunk boundary."""
    provider = FakeProvider(
        ProviderRateLimitError(), "{}", EMPTY, ProviderUnavailableError(), "{}", EMPTY, EMPTY, EMPTY
    )
    settings = Settings(max_concurrency=1, max_chunk_bytes=LIMIT, max_provider_retries=1)
    result = await ReviewService(lambda _: provider, settings).review(MULTI)
    assert [len(turns) for turns in provider.calls] == [2, 2, 4, 2, 2, 4, 2, 2]
    assert result.meta.attempts == 8
    assert result.meta.chunks == 4
    assert delay.await_args_list == [call(1), call(1)]


async def test_zero_retries(delay: AsyncMock) -> None:
    """Allow disabling transient retries."""
    provider = FakeProvider(ProviderRateLimitError())
    with pytest.raises(ProviderRateLimitError):
        await ReviewService(lambda _: provider, Settings(max_provider_retries=0)).review(COMMAND)
    delay.assert_not_awaited()
