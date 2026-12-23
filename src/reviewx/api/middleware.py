"""HTTP request correlation and server spans without body or header capture."""

from time import perf_counter
from uuid import uuid4

from opentelemetry import trace
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from reviewx.logging_setup import log_operation, request_log
from reviewx.telemetry import Telemetry


class RequestTelemetry:
    """Observe the ASGI response without buffering the body."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap the next ASGI application."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Create a fresh request ID and continue only the incoming traceparent."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        telemetry: Telemetry = scope["app"].state.telemetry
        request_id = uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        parent = Headers(scope=scope).get("traceparent", "")
        context = TraceContextTextMapPropagator().extract({"traceparent": parent})
        with telemetry.tracer.start_as_current_span(
            "HTTP request",
            context=context,
            kind=trace.SpanKind.SERVER,
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            trace_id = trace.format_trace_id(span.get_span_context().trace_id)
            span.set_attribute("review.request_id", request_id)
            with request_log(request_id, trace_id):
                await self._observe(scope, receive, send, telemetry, span)

    async def _observe(
        self, scope: Scope, receive: Receive, send: Send, telemetry: Telemetry, span: trace.Span
    ) -> None:
        status = 500
        started = perf_counter()

        async def send_response(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = scope["state"]["request_id"]
            await send(message)

        try:
            await self.app(scope, receive, send_response)
        except Exception:
            # Starlette re-raises unexpected failures after its 500 handler.
            # Do not let the ASGI server print untrusted exception values.
            span.set_status(trace.StatusCode.ERROR)
            raise RuntimeError("Unhandled ReviewX request failure") from None
        finally:
            route = getattr(scope.get("route"), "path", "unmatched")
            method = scope["method"] if scope["method"] in {"GET", "POST"} else "OTHER"
            name = f"{method} {route}"
            span.update_name(name)
            span.set_attribute("http.request.method", method)
            span.set_attribute("http.route", route)
            span.set_attribute("http.response.status_code", status)
            if status >= 500:
                span.set_status(trace.StatusCode.ERROR)
            telemetry.requests.add(1, {"route": route, "status": status})
            log_operation(name, perf_counter() - started, status=status)
