"""Bounded, opt-in operational events. Payloads contain counters and fixed labels."""
from __future__ import annotations

import hashlib
import logging
from threading import Lock
from time import perf_counter as monotonic
from uuid import uuid4

_LOG = logging.getLogger("component_d.observability")
_PARENTS = {"reranking": ("validation",), "selection": ("reranking",),
            "authority": ("selection",), "conflicts": ("selection",),
            "coverage": ("authority", "conflicts"), "context": ("coverage",),
            "packaging": ("context",)}


class PipelineObserver:
    def __init__(self, request_id, config, sink=None):
        self.execution_id = uuid4().hex
        self.query_id = hashlib.sha256(request_id.encode("utf-8")).hexdigest()[:16]
        self.level = getattr(logging, config.observability_log_level)
        self.limit, self.sink = config.trace_max_events, sink
        self.started, self.lock = monotonic(), Lock()
        self.events = []
        self.dropped = self.sink_failures = self.sequence = 0
        self.summaries = {}

    def emit(self, event, stage, **fields):
        # Callers supply fixed labels and numerical counters only.
        with self.lock:
            self.sequence += 1
            record = {"event": event, "pipeline_execution_id": self.execution_id,
                      "query_id": self.query_id, "stage": stage,
                      "stage_execution_id": f"{self.execution_id}:{stage}",
                      "dependencies": _PARENTS.get(stage, ()), **fields}
            if len(self.events) < self.limit:
                self.events.append(record)
            else:
                self.dropped += 1
                return
        try:
            if self.sink:
                self.sink(dict(record))
            else:
                _LOG.log(self.level, event, extra={"component_d_event": record})
        except Exception:
            with self.lock:
                self.sink_failures += 1

    def summary(self, stage, **counts):
        with self.lock:
            self.summaries[stage] = counts

    def span_id(self, stage):
        with self.lock:
            self.sequence += 1
            return f"{self.execution_id}:{stage}:{self.sequence}"

    def finish(self, status):
        duration = max(0.0, monotonic() - self.started)
        self.emit("pipeline_complete", "pipeline", status=status, duration_seconds=duration)
        with self.lock:
            return {"pipeline_execution_id": self.execution_id, "query_id": self.query_id,
                    "duration_seconds": duration, "events": tuple(self.events),
                    "events_dropped": self.dropped, "sink_failures": self.sink_failures,
                    "stage_summaries": dict(self.summaries)}
