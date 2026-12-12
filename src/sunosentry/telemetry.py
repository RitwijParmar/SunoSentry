"""Opt-in OpenTelemetry. Never emit utterances, operator identities or bearer tokens."""

import os
from functools import lru_cache

from opentelemetry import trace


@lru_cache
def tracer():
    if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        provider = TracerProvider(resource=Resource.create({"service.name": "sunosentry"}))
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        return provider.get_tracer("sunosentry.dispatch")
    return trace.get_tracer("sunosentry.dispatch")
