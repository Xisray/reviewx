"""Validate trace relationships, metric values and privacy at the HTTP boundary."""

import asyncio
import logging
import traceback
from collections.abc import Iterator
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
import respx
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import Histogram, InMemoryMetricReader, Sum
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode

from reviewx.api.deps import get_review_service
from reviewx.application.review_service import ReviewService
from reviewx.config import Settings
from reviewx.main import create_app
from reviewx.telemetry import Telemetry

pytestmark = pytest.mark.anyio
URL = "https://api.openai.com/v1/chat/completions"
TRACE_ID = "1234567890abcdef1234567890abcdef"
KEY = "private-key-123"
CODE = "private_code()"
BODY = {
    "diff": f"--- /dev/null\n+++ b/private_file.py\n@@ -0,0 +1 @@\n+{CODE}\n",
    "api_key": KEY,
    "provider": "openai",
    "model": "private-model",
}


@pytest.fixture
def capture() -> Iterator[tuple[Telemetry, InMemorySpanExporter, InMemoryMetricReader]]:
    """Provide fresh instrumentation without replacing any global providers."""
    spans = InMemorySpanExporter()
    traces = TracerProvider(shutdown_on_exit=False)
    traces.add_span_processor(SimpleSpanProcessor(spans))
    reader = InMemoryMetricReader()
    meters = MeterProvider(metric_readers=[reader], shutdown_on_exit=False)
    try:
        yield Telemetry(traces, meters), spans, reader
    finally:
        traces.shutdown()
        meters.shutdown()


async def test_review_telemetry(
    capture: tuple[Telemetry, InMemorySpanExporter, InMemoryMetricReader],
    respx_mock: respx.MockRouter,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Correlate a recovered provider error and a schema retry without recording input."""
    telemetry, exporter, reader = capture
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr("reviewx.application.review_service.sleep", AsyncMock())
    app = create_app(Settings(log_level="DEBUG"), telemetry=telemetry)
    respx_mock.post(URL).mock(
        side_effect=[
            httpx.Response(429, text=KEY),
            httpx.Response(
                200, json={"choices": [{"message": {"content": '{"private-reply":1}'}}]}
            ),
            httpx.Response(200, json={"choices": [{"message": {"content": '{"comments":[]}'}}]}),
        ]
    )
    headers = {
        "traceparent": f"00-{TRACE_ID}-1234567890abcdef-01",
        "x-request-id": KEY,
        "tracestate": "secret=private-state",
        "authorization": KEY,
    }
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        response = await client.post("/api/review", json=BODY, headers=headers)
    assert response.status_code == 200
    request_id = response.headers["x-request-id"]
    assert len(request_id) == 32 and request_id != KEY
    spans = exporter.get_finished_spans()
    (server,) = [s for s in spans if s.kind == SpanKind.SERVER]
    assert server.name == "POST /api/review"
    assert server.attributes and server.attributes["review.request_id"] == request_id
    assert server.parent and server.parent.is_remote
    assert all(s.context and s.context.trace_id == int(TRACE_ID, 16) for s in spans)
    assert {
        "review.parse",
        "review.split",
        "review.validate",
        "review.risk",
        "review.annotate",
    } <= {s.name for s in spans}
    (chunk,) = [s for s in spans if s.name == "review.chunk"]
    assert chunk.parent == server.context
    calls = [s for s in spans if s.kind == SpanKind.CLIENT]
    assert len(calls) == 3 and all(s.parent == chunk.context for s in calls)
    assert calls[0].status.status_code == StatusCode.ERROR
    assert all(not s.events for s in spans)

    data = reader.get_metrics_data()
    assert data is not None
    metrics = {
        m.name: m.data
        for resource in data.resource_metrics
        for scope in resource.scope_metrics
        for m in scope.metrics
    }
    requests = metrics["reviewx.http.requests"]
    assert isinstance(requests, Sum) and requests.data_points[0].value == 1
    retries = metrics["reviewx.llm.retries"]
    assert isinstance(retries, Sum)
    assert {p.attributes["reason"]: p.value for p in retries.data_points if p.attributes} == {
        "ProviderRateLimitError": 1,
        "invalid_response": 1,
    }
    duration = metrics["reviewx.llm.duration"]
    assert isinstance(duration, Histogram)
    assert sum(p.count for p in duration.data_points) == 3
    assert sum(p.sum for p in duration.data_points) > 0
    logs = [r for r in caplog.records if r.name == "reviewx"]
    assert logs and "attempts=3" in logs[-1].getMessage()
    assert all(
        r.__dict__["trace_id"] == TRACE_ID and r.__dict__["request_id"] == request_id for r in logs
    )
    captured = caplog.text + data.to_json() + "".join(s.to_json() for s in spans)
    for secret in (CODE, KEY, "private_file", "private-model", "private-reply", "private-state"):
        assert secret not in captured


async def test_concurrent_requests(
    capture: tuple[Telemetry, InMemorySpanExporter, InMemoryMetricReader],
    caplog: pytest.LogCaptureFixture,
    respx_mock: respx.MockRouter,
) -> None:
    """Keep identifiers distinct on success, validation and provider errors."""
    telemetry, exporter, reader = capture
    app = create_app(Settings(max_provider_retries=0), telemetry=telemetry)
    caplog.set_level(logging.INFO)
    respx_mock.post(URL).respond(503, text=KEY)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        responses = await asyncio.gather(
            client.get("/health"),
            client.post("/api/review", json={"api_key": KEY}),
            client.post("/api/review", json=BODY),
        )
    assert [r.status_code for r in responses] == [200, 422, 502]
    ids = {r.headers["x-request-id"] for r in responses}
    assert len(ids) == 3
    records = [r for r in caplog.records if r.name == "reviewx"]
    assert {r.__dict__["request_id"] for r in records} == ids
    assert len({r.__dict__["trace_id"] for r in records}) == 3
    spans = exporter.get_finished_spans()
    servers = [s for s in spans if s.kind == SpanKind.SERVER]
    assert sum(s.status.status_code == StatusCode.ERROR for s in servers) == 1
    data = reader.get_metrics_data()
    assert data is not None
    captured = caplog.text + data.to_json() + "".join(s.to_json() for s in spans)
    assert KEY not in captured and CODE not in captured


@pytest.mark.parametrize(
    ("variable", "paths"),
    [
        (None, set()),
        ("OTEL_EXPORTER_OTLP_ENDPOINT", {"/v1/traces", "/v1/metrics"}),
        ("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", {"/custom-traces"}),
        ("OTEL_EXPORTER_OTLP_METRICS_ENDPOINT", {"/custom-metrics"}),
    ],
)
async def test_export_on_shutdown(
    variable: str | None,
    paths: set[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise real SDK serialization and shutdown with HTTP transport mocked."""
    base = "http://collector.test:4318"
    if variable:
        monkeypatch.setenv(variable, base if len(paths) == 2 else base + next(iter(paths)))
    # urllib3 otherwise probes IPv6 by binding a local socket at import time.
    monkeypatch.setattr("socket.has_ipv6", False)
    send = Mock(return_value=Mock(status_code=200, reason="OK", content=b""))
    monkeypatch.setattr("requests.Session.request", send)
    app = create_app()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        response = await client.post("/api/review", json={"api_key": KEY, "diff": CODE})
        assert response.status_code == 422
    assert {call.kwargs["url"] for call in send.call_args_list} == {base + p for p in paths}
    for call in send.call_args_list:
        payload = call.kwargs["data"]
        assert b"reviewx" in payload
        assert KEY.encode() not in payload and CODE.encode() not in payload


async def test_unexpected_error_is_sanitized(
    capture: tuple[Telemetry, InMemorySpanExporter, InMemoryMetricReader],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Keep arbitrary exception values out of the traceback shown by the ASGI server."""
    telemetry, exporter, _ = capture
    app = create_app(telemetry=telemetry)

    async def fail() -> ReviewService:
        raise ValueError(f"{KEY} {CODE}")

    app.dependency_overrides[get_review_service] = fail
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        with pytest.raises(RuntimeError, match="Unhandled ReviewX") as failure:
            await client.post("/api/review", json=BODY)
    (server,) = exporter.get_finished_spans()
    assert server.status.status_code == StatusCode.ERROR
    assert server.attributes and server.attributes["http.response.status_code"] == 500
    output = "".join(traceback.format_exception(failure.value)) + caplog.text + server.to_json()
    assert KEY not in output and CODE not in output
