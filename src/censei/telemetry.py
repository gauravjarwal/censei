"""Sends traces to any OpenTelemetry collector. Off unless OTEL_EXPORTER_OTLP_ENDPOINT is set.

Every step is in the database either way. This is for watching many questions in one place.
"""

import os

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from structlog.typing import EventDict, WrappedLogger

tracer = trace.get_tracer("censei")


def start(app: FastAPI) -> TracerProvider | None:
    """The exporter reads the address and its headers from the standard variables itself."""
    if not os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return None
    provider = TracerProvider(resource=Resource.create({SERVICE_NAME: "censei-api"}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    FastAPIInstrumentor.instrument_app(
        app, tracer_provider=provider, excluded_urls="health", exclude_spans=["send", "receive"]
    )
    return provider


def add_trace_id(_: WrappedLogger, __: str, event: EventDict) -> EventDict:
    """So that a log line leads to its trace."""
    context = trace.get_current_span().get_span_context()
    if context.is_valid:
        event["trace_id"] = trace.format_trace_id(context.trace_id)
    return event
