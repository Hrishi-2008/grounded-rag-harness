"""Spans and structured logs (docs/component_b.md section 12).

Spans use the OpenTelemetry API; without an SDK configured they are no-ops, so library users pay
nothing. `setup_tracing()` installs a console exporter for local runs. Logs are one JSON object
per line on the `component_b.calls` logger. Chunk text and query text never go in them: query
text is written only to the `search_audit` table.
"""

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from opentelemetry import trace
from opentelemetry.trace import Span, Status, StatusCode

tracer = trace.get_tracer("component_b")
calls_log = logging.getLogger("component_b.calls")


def setup_tracing(console: bool = True):
    """Install an SDK tracer provider (optionally printing spans). Returns the provider."""
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor

    provider = TracerProvider()
    if console:
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
    trace.set_tracer_provider(provider)
    global tracer
    tracer = provider.get_tracer("component_b")
    return provider


@contextmanager
def span(name: str, **attributes: Any) -> Iterator[Span]:
    """A span carrying request_id / trace_id (and anything else) as `b.*` attributes."""
    with tracer.start_as_current_span(name) as s:
        for key, value in attributes.items():
            if value is not None:
                s.set_attribute(f"b.{key}", value)
        try:
            yield s
        except Exception as exc:
            code = getattr(exc, "error_code", None)
            s.set_attribute("b.error_code", str(code) if code else type(exc).__name__)
            s.set_status(Status(StatusCode.ERROR))
            raise


def current_trace_id() -> str | None:
    ctx = trace.get_current_span().get_span_context()
    return f"{ctx.trace_id:032x}" if ctx.is_valid else None


def log_call(op: str, **fields: Any) -> None:
    """One JSON line. Callers must not pass chunk text or query text."""
    line = {
        "ts": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "component": "B",
        "op": op,
        **fields,
    }
    calls_log.info(json.dumps(line, default=str, ensure_ascii=False))
