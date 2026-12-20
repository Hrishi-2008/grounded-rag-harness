"""Optional OpenTelemetry adapter around `c_retrieval.tracing.emit()`.

Requires `opentelemetry-api` (from `requirements-optional.txt`). Core `c_retrieval`
never imports this module automatically, keeping core runtime standard-library-only.

Security guarantee: Spans are populated strictly from `tracing.build_trace_payload()`'s
whitelisted IDs, 8-char SHA-256 hashes, integer counts/lengths, and timings. Raw query
text, raw `user_id` / `subjects`, and chunk text are structurally excluded.
"""
from __future__ import annotations

from typing import Any

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode, Tracer

from . import tracing

_ALLOWED_SCALAR_KEYS = (
    "request_id",
    "trace_id",
    "tenant_id",
    "user_hash",
    "query_hash",
    "query_len",
    "query_type",
    "strategy",
    "sub_queries",
    "filter_hash",
    "refinement_attempt",
    "status",
    "status_reason",
    "error_code",
)


def _to_otel_attributes(payload: dict[str, Any]) -> dict[str, Any]:
    """Maps a sanitized trace payload to flat OpenTelemetry span attributes."""
    attrs: dict[str, Any] = {}
    for key in _ALLOWED_SCALAR_KEYS:
        val = payload.get(key)
        if val is not None:
            attrs[f"retrieval.{key}"] = val

    warnings = payload.get("warnings") or ()
    attrs["retrieval.warnings"] = tuple(str(w) for w in warnings)

    for step_name, ms in (payload.get("timings_ms") or {}).items():
        if ms is not None:
            attrs[f"retrieval.timings_ms.{step_name}"] = float(ms)

    for count_name, num in (payload.get("counts") or {}).items():
        if num is not None:
            attrs[f"retrieval.counts.{count_name}"] = int(num)
    return attrs


class OtelTraceAdapter:
    """Listens to `c_retrieval.tracing.emit()` and exports sanitized OpenTelemetry spans.

    Usage:
        adapter = OtelTraceAdapter().install()
        # ... call retrieve(...) ...
        adapter.uninstall()

    Or as a context manager:
        with OtelTraceAdapter(tracer):
            result = retrieve(request, kb)
    """

    def __init__(self, tracer: Tracer | None = None, span_name: str = "c_retrieval.retrieve"):
        self._tracer = tracer or trace.get_tracer("c_retrieval")
        self._span_name = span_name
        self._installed = False

    def handle_payload(self, payload: dict[str, Any]) -> None:
        attrs = _to_otel_attributes(payload)
        with self._tracer.start_as_current_span(self._span_name, attributes=attrs) as span:
            if payload.get("status") == "error":
                err_code = str(payload.get("error_code") or "retrieval_error")
                span.set_status(Status(StatusCode.ERROR, description=err_code))
            else:
                span.set_status(Status(StatusCode.OK))

    def install(self) -> "OtelTraceAdapter":
        if not self._installed:
            tracing.add_listener(self.handle_payload)
            self._installed = True
        return self

    def uninstall(self) -> None:
        if self._installed:
            tracing.remove_listener(self.handle_payload)
            self._installed = False

    def __enter__(self) -> "OtelTraceAdapter":
        return self.install()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.uninstall()
