"""Coordinate a complete stateless review across independent diff chunks."""

import asyncio
import json
from asyncio import sleep
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import ValidationError

from reviewx.application.ports import (
    LLMProvider,
    LLMResponseError,
    Message,
    ProviderError,
    ProviderTimeoutError,
    TransientProviderError,
)
from reviewx.application.prompts import build_messages, correction_messages
from reviewx.config import Settings
from reviewx.domain.annotate import annotate_diff
from reviewx.domain.chunking import DiffChunk, split_diff
from reviewx.domain.diff import ParsedDiff, parse_diff
from reviewx.domain.models import (
    LLMResponse,
    ProviderName,
    ReviewCommand,
    ReviewComment,
    ReviewMeta,
    ReviewResult,
)
from reviewx.domain.risk import calculate_risk
from reviewx.telemetry import LOCAL_TELEMETRY, Telemetry


@dataclass(frozen=True, slots=True)
class _ChunkResult:
    comments: tuple[ReviewComment, ...]
    attempts: int
    dropped: int


def _validate_response(response: str, key: str) -> LLMResponse:
    # Never include an echoed credential in a correction prompt.
    if key in response:
        raise LLMResponseError
    text = response.strip()
    opening, separator, body = text.partition("\n")
    if separator and opening.strip().lower() in {"```json", "```"} and body.endswith("```"):
        text = body[:-3].strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        raise
    except (RecursionError, ValueError):
        # Excessive nesting or oversized integers also require a corrected reply.
        raise json.JSONDecodeError("Invalid JSON", "", 0) from None
    review = LLMResponse.model_validate(data)
    # JSON escapes can conceal a credential in an otherwise valid finding.
    for comment in review.comments:
        if key in comment.message or key in (comment.suggestion or ""):
            raise LLMResponseError
    return review


class ReviewService:
    """Run reviews with independent concurrency and retry budgets per request."""

    def __init__(
        self,
        get_provider: Callable[[ProviderName], LLMProvider],
        settings: Settings,
        telemetry: Telemetry = LOCAL_TELEMETRY,
    ) -> None:
        """Bind the provider factory and immutable application settings."""
        self._get_provider = get_provider
        self._settings = settings
        self._telemetry = telemetry

    async def review(self, command: ReviewCommand) -> ReviewResult:
        """Validate, review and annotate the full patch within one deadline.

        Raises:
            InvalidDiffError: No valid Python changes were found.
            DiffTooLargeError: The input or a single rendered line exceeds its limit.
            ProviderError: A provider failed or the request deadline expired.
            LLMResponseError: A chunk exhausted its model response attempts.
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._settings.request_deadline_seconds
        try:
            async with asyncio.timeout_at(deadline):
                with self._telemetry.stage("review.parse"):
                    diff = parse_diff(command.diff, max_diff_bytes=self._settings.max_diff_bytes)
                with self._telemetry.stage("review.split") as span:
                    chunks = split_diff(diff, max_chunk_bytes=self._settings.max_chunk_bytes)
                    span.set_attribute("review.chunks", len(chunks))
                if loop.time() >= deadline:
                    raise ProviderTimeoutError
                results = await self._review_chunks(command, chunks)
                result = self._merge(command, diff, results)
                if loop.time() >= deadline:
                    raise ProviderTimeoutError
                return result
        except TimeoutError:
            raise ProviderTimeoutError from None

    async def _review_chunks(
        self, command: ReviewCommand, chunks: tuple[DiffChunk, ...]
    ) -> list[_ChunkResult]:
        provider = self._get_provider(command.provider)
        pending = enumerate(chunks)
        completed: dict[int, _ChunkResult] = {}

        async def worker() -> None:
            # Advancing the shared iterator never yields to another worker.
            for index, chunk in pending:
                with self._telemetry.stage("review.chunk") as span:
                    span.set_attribute("review.chunk.index", index)
                    completed[index] = await self._review_chunk(provider, command, chunk)

        try:
            async with asyncio.TaskGroup() as group:
                for _ in range(min(len(chunks), self._settings.max_concurrency)):
                    group.create_task(worker())
        except* (ProviderError, LLMResponseError) as failures:
            # TaskGroup has already cancelled and joined all sibling workers.
            raise failures.exceptions[0] from None
        return [completed[index] for index in range(len(chunks))]

    async def _review_chunk(
        self, provider: LLMProvider, command: ReviewCommand, chunk: DiffChunk
    ) -> _ChunkResult:
        messages = build_messages(chunk, language=command.language)
        retries = 0
        answers = 0
        retry_reason: str | None = None
        while True:
            if retry_reason:
                self._telemetry.retries.add(
                    1, {"provider": command.provider.value, "reason": retry_reason}
                )
            try:
                response = await self._complete(provider, command, messages)
            except TransientProviderError as exc:
                if retries >= self._settings.max_provider_retries:
                    raise
                retry_reason = type(exc).__name__
                await sleep(2**retries)
                retries += 1
                continue

            answers += 1
            try:
                with self._telemetry.stage("review.validate"):
                    review = _validate_response(response, command.api_key.get_secret_value())
                    accepted = chunk.filter_comments(review.comments)
            except (json.JSONDecodeError, ValidationError) as error:
                if answers >= self._settings.max_attempts:
                    raise LLMResponseError from None
                retry_reason = "invalid_response"
                messages = correction_messages(messages, response, error)
                continue

            return _ChunkResult(accepted, answers + retries, len(review.comments) - len(accepted))

    async def _complete(
        self, provider: LLMProvider, command: ReviewCommand, messages: tuple[Message, ...]
    ) -> str:
        try:
            with self._telemetry.stage("llm.complete", provider=command.provider.value):
                async with asyncio.timeout(self._settings.llm_timeout_seconds):
                    return await provider.complete(
                        messages, model=command.model, api_key=command.api_key
                    )
        except TimeoutError:
            raise ProviderTimeoutError from None

    def _merge(
        self, command: ReviewCommand, diff: ParsedDiff, results: list[_ChunkResult]
    ) -> ReviewResult:
        comments = tuple(comment for result in results for comment in result.comments)
        with self._telemetry.stage("review.risk"):
            risk = calculate_risk(comments, self._settings.risk_weights)
        with self._telemetry.stage("review.annotate"):
            annotated = annotate_diff(diff, comments)
        return ReviewResult(
            comments=comments,
            annotated_diff=annotated,
            risk_score=risk,
            meta=ReviewMeta(
                provider=command.provider,
                model=command.model,
                chunks=len(results),
                attempts=sum(result.attempts for result in results),
                dropped_comments=sum(result.dropped for result in results),
            ),
        )
