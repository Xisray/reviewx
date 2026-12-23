"""Application-scoped OpenTelemetry instruments and optional OTLP/HTTP export."""

import os
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from time import perf_counter

from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from reviewx.logging_setup import count_call, log_operation


class Telemetry:
    """Shared instruments without process-global SDK registration."""

    def __init__(self, traces: trace.TracerProvider, meters: metrics.MeterProvider) -> None:
        """Bind instruments to the supplied SDK or test providers."""
        self.tracer = traces.get_tracer("reviewx")
        meter = meters.get_meter("reviewx")
        self.requests = meter.create_counter("reviewx.http.requests", unit="{request}")
        self.retries = meter.create_counter("reviewx.llm.retries", unit="{retry}")
        self.duration = meter.create_histogram("reviewx.llm.duration", unit="s")

    @contextmanager
    def stage(self, name: str, *, provider: str | None = None) -> Iterator[trace.Span]:
        """Trace a stage without capturing potentially sensitive exception messages."""
        start = perf_counter()
        kind = trace.SpanKind.CLIENT if provider else trace.SpanKind.INTERNAL
        with self.tracer.start_as_current_span(
            name, kind=kind, record_exception=False, set_status_on_exception=False
        ) as span:
            if provider:
                count_call(provider)
                span.set_attribute("review.provider", provider)
            outcome = "ok"
            try:
                yield span
            except BaseException:
                outcome = "error"
                span.set_status(trace.StatusCode.ERROR)
                raise
            finally:
                duration = perf_counter() - start
                if provider:
                    self.duration.record(duration, {"provider": provider, "outcome": outcome})
                log_operation(name, duration)


# Direct service calls and ASGI clients without lifespan still get real trace IDs.
LOCAL_TELEMETRY = Telemetry(
    TracerProvider(resource=Resource({"service.name": "reviewx"}), shutdown_on_exit=False),
    metrics.NoOpMeterProvider(),
)


@contextmanager
def otlp_telemetry() -> Iterator[Telemetry]:
    """Own and flush exporters only for signals with configured endpoints."""
    resource = Resource({"service.name": os.getenv("OTEL_SERVICE_NAME") or "reviewx"})
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
    with ExitStack() as stack:
        readers = []
        if endpoint or os.getenv("OTEL_EXPORTER_OTLP_METRICS_ENDPOINT"):
            readers.append(PeriodicExportingMetricReader(OTLPMetricExporter()))
        meters = MeterProvider(metric_readers=readers, resource=resource, shutdown_on_exit=False)
        stack.callback(meters.shutdown)
        traces = TracerProvider(resource=resource, shutdown_on_exit=False)
        stack.callback(traces.shutdown)
        if endpoint or os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
            traces.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        yield Telemetry(traces, meters)
