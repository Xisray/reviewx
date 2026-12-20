"""Exercise the review HTTP boundary without network access."""

import json
from collections.abc import AsyncIterator

import httpx
import pytest
import respx
from fastapi import FastAPI

from reviewx.api.deps import get_review_service
from reviewx.application.review_service import ReviewService
from reviewx.config import Settings
from reviewx.main import create_app

pytestmark = pytest.mark.anyio
ENDPOINT = "/api/review"
UPSTREAM = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
KEY = "private-test-key"
DIFF = "--- /dev/null\n+++ b/app.py\n@@ -0,0 +1 @@\n+private_code()\n"
BODY = {"diff": DIFF, "provider": "gemini", "model": "test-model", "api_key": KEY}


@pytest.fixture
def app() -> FastAPI:
    """Keep upstream failure tests deterministic."""
    return create_app(Settings(max_diff_bytes=200, max_provider_retries=0, max_attempts=2))


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """Start the application and route requests through its ASGI stack."""
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api,
    ):
        yield api


def _check_error(response: httpx.Response, status: int, code: str) -> None:
    assert response.status_code == status
    assert len(response.headers["x-request-id"]) == 32
    body = response.json()
    assert body == {"error": {"code": code, "message": body["error"]["message"]}}
    assert body["error"]["message"]
    assert KEY not in response.text
    assert "private_code" not in response.text


async def test_review(
    client: httpx.AsyncClient, respx_mock: respx.MockRouter, caplog: pytest.LogCaptureFixture
) -> None:
    """Check the entire request path including the provider, filtering and annotation."""
    caplog.set_level("DEBUG")
    finding = {
        "file": "app.py",
        "line": 1,
        "severity": "high",
        "category": "bug",
        "message": "Check the call",
        "confidence": 0.9,
        "suggestion": None,
    }
    text = json.dumps({"comments": [finding, finding | {"line": 2}]})
    route = respx_mock.post(UPSTREAM).respond(json={"choices": [{"message": {"content": text}}]})
    response = await client.post(ENDPOINT, json=BODY)
    assert response.status_code == 200
    assert response.json() == {
        "comments": [finding],
        "annotated_diff": DIFF + "#REVIEW [HIGH][bug] Check the call\n",
        "risk_score": pytest.approx(0.315),
        "meta": {
            "provider": "gemini",
            "model": "test-model",
            "chunks": 1,
            "attempts": 1,
            "dropped_comments": 1,
        },
    }
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {KEY}"
    assert KEY not in response.text + caplog.text
    assert "private_code" not in caplog.text


@pytest.mark.parametrize(
    ("payload", "status", "code"),
    [
        ({"api_key": KEY}, 422, "validation_error"),
        (BODY | {"provider": "unknown"}, 422, "validation_error"),
        (BODY | {"language": "java"}, 422, "validation_error"),
        (BODY | {"base_url": "https://example.org"}, 422, "validation_error"),
        (BODY | {"model": "model-" + KEY}, 422, "validation_error"),
        (BODY | {"diff": DIFF.replace("private_code", KEY)}, 422, "validation_error"),
        (BODY | {"diff": ""}, 422, "validation_error"),
        (BODY | {"diff": "private_code"}, 400, "invalid_diff"),
        (BODY | {"diff": "я" * 101}, 413, "diff_too_large"),
    ],
)
async def test_invalid_input(
    client: httpx.AsyncClient,
    respx_mock: respx.MockRouter,
    payload: dict[str, str],
    status: int,
    code: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Suppress invalid field values and skip provider calls."""
    caplog.set_level("DEBUG")
    _check_error(await client.post(ENDPOINT, json=payload), status, code)
    assert KEY not in caplog.text and "private_code" not in caplog.text
    assert not respx_mock.calls


async def test_broken_json(client: httpx.AsyncClient) -> None:
    """Replace the framework's raw validation details even for malformed JSON."""
    response = await client.post(
        ENDPOINT, content='{"api_key":"' + KEY + '",', headers={"Content-Type": "application/json"}
    )
    _check_error(response, 422, "validation_error")


@pytest.mark.parametrize(
    ("upstream", "status", "code"),
    [
        (401, 401, "llm_auth_failed"),
        (429, 429, "llm_rate_limited"),
        (503, 502, "llm_unavailable"),
        (400, 502, "llm_request_rejected"),
        (504, 504, "llm_timeout"),
    ],
)
async def test_upstream_errors(
    client: httpx.AsyncClient, respx_mock: respx.MockRouter, upstream: int, status: int, code: str
) -> None:
    """Keep upstream bodies out of the public error response."""
    route = respx_mock.post(UPSTREAM).respond(upstream, text=KEY)
    _check_error(await client.post(ENDPOINT, json=BODY), status, code)
    assert route.call_count == 1


async def test_invalid_review(client: httpx.AsyncClient, respx_mock: respx.MockRouter) -> None:
    """Report a distinct 502 after the model exhausts the validation budget."""
    route = respx_mock.post(UPSTREAM).respond(json={"choices": [{"message": {"content": "{}"}}]})
    _check_error(await client.post(ENDPOINT, json=BODY), 502, "llm_invalid_response")
    assert route.call_count == 2


async def test_dependency_override(app: FastAPI, client: httpx.AsyncClient) -> None:
    """Allow tests to substitute the service with stricter chunk limits."""

    async def limited_service() -> ReviewService:
        return ReviewService(app.state.get_provider, Settings(max_chunk_bytes=1))

    app.dependency_overrides[get_review_service] = limited_service
    _check_error(await client.post(ENDPOINT, json=BODY), 413, "diff_too_large")


async def test_routing_errors(client: httpx.AsyncClient) -> None:
    """Preserve routing status and Allow while using the shared error envelope."""
    _check_error(await client.get("/unknown"), 404, "not_found")
    response = await client.get(ENDPOINT)
    _check_error(response, 405, "method_not_allowed")
    assert "POST" in response.headers["allow"]


async def test_unexpected_error(app: FastAPI) -> None:
    """Never expose internal exception messages to callers."""

    async def fail() -> ReviewService:
        raise RuntimeError(KEY)

    app.dependency_overrides[get_review_service] = fail
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as api:
        _check_error(await api.post(ENDPOINT, json=BODY), 500, "internal_error")


async def test_openapi(client: httpx.AsyncClient) -> None:
    """Publish the real schemas, including the custom validation response."""
    spec = (await client.get("/openapi.json")).json()
    schemas = spec["components"]["schemas"]
    assert schemas["ReviewRequest"]["properties"]["api_key"]["writeOnly"]
    assert "api_key" not in schemas["ReviewResponse"]["properties"]
    responses = spec["paths"][ENDPOINT]["post"]["responses"]
    for status in ("200", "400", "401", "413", "422", "429", "500", "502", "504"):
        model = "ReviewResponse" if status == "200" else "ErrorResponse"
        schema = responses[status]["content"]["application/json"]["schema"]
        assert schema == {"$ref": f"#/components/schemas/{model}"}


async def test_multiple_chunks(app: FastAPI, respx_mock: respx.MockRouter) -> None:
    """Combine independent reviews at the public endpoint using configured limits."""
    app.state.settings = Settings(max_chunk_bytes=28)
    diff = "--- /dev/null\n+++ b/app.py\n@@ -0,0 +1,2 @@\n+a\n+b\n"

    def reply(request: httpx.Request) -> httpx.Response:
        prompt = json.loads(request.content)["messages"][1]["content"]
        line = 1 if "+a" in prompt else 2
        finding = {
            "file": "app.py",
            "line": line,
            "severity": "critical",
            "category": "bug",
            "message": f"Check {line}",
            "confidence": 1,
        }
        text = json.dumps({"comments": [finding]})
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})

    route = respx_mock.post(UPSTREAM).mock(side_effect=reply)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as api,
    ):
        response = await api.post(ENDPOINT, json=BODY | {"diff": diff})
    assert response.status_code == 200
    data = response.json()
    assert [item["line"] for item in data["comments"]] == [1, 2]
    assert data["meta"]["chunks"] == data["meta"]["attempts"] == route.call_count == 2
    assert data["risk_score"] == pytest.approx(0.84)


@pytest.mark.parametrize("field", ["message", "suggestion", "malformed"])
async def test_echoed_key(
    client: httpx.AsyncClient,
    respx_mock: respx.MockRouter,
    field: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Reject reflected credentials before returning or retrying the upstream reply."""
    finding = {
        "file": "app.py",
        "line": 1,
        "severity": "high",
        "category": "bug",
        "message": "Check the call",
        "confidence": 0.9,
        field: KEY,
    }
    text = json.dumps({"comments": [finding]})
    if field == "suggestion":
        text = text.replace("-", r"\u002d")
    elif field == "malformed":
        text = KEY
    route = respx_mock.post(UPSTREAM).respond(json={"choices": [{"message": {"content": text}}]})
    _check_error(await client.post(ENDPOINT, json=BODY), 502, "llm_invalid_response")
    assert route.call_count == 1
    assert KEY not in caplog.text
