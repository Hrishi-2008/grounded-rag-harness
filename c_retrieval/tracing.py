import hashlib
import json
import logging
from typing import Callable

log = logging.getLogger("c_retrieval")
_listeners: list[Callable[[dict], None]] = []


def _h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:8]


def build_trace_payload(request, profile, plan, filt, timings, counts, result) -> dict:
    """Constructs the sanitized trace dictionary. Ids, hashes and lengths only: never query or chunk text."""
    return {
        "event": "retrieval",
        "request_id": request.request_id,
        "trace_id": request.trace_id,
        "tenant_id": getattr(request.identity, "tenant_id", None),
        "user_hash": _h(getattr(request.identity, "user_id", "") or ""),
        "query_hash": _h(request.query or ""),
        "query_len": len(request.query or ""),
        "query_type": getattr(profile, "type", None),
        "strategy": getattr(plan, "strategy", None),
        "sub_queries": len(plan.sub_queries) if plan else 0,
        "filter_hash": _h(f"{filt.tenant_id}|{sorted(filt.subjects)}") if filt else None,
        "refinement_attempt": request.refinement.attempt if request.refinement else None,
        "timings_ms": dict(timings),
        "counts": dict(counts),
        "status": result.status,
        "status_reason": result.status_reason,
        "warnings": list(result.warnings),
        "error_code": result.error.code if result.error else None,
    }


def add_listener(fn: Callable[[dict], None]) -> None:
    """Registers a trace listener (e.g. OpenTelemetry adapter) receiving sanitized trace payloads."""
    if fn not in _listeners:
        _listeners.append(fn)


def remove_listener(fn: Callable[[dict], None]) -> None:
    """Unregisters a previously registered trace listener."""
    if fn in _listeners:
        _listeners.remove(fn)


def emit(request, profile, plan, filt, timings, counts, result):
    """One JSON line per request. Ids, hashes and lengths only: never query or chunk text."""
    payload = build_trace_payload(request, profile, plan, filt, timings, counts, result)
    log.info(json.dumps(payload))
    for listener in tuple(_listeners):
        listener(payload)
