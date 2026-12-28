"""Cooperative execution deadlines and cancellation for an assessment."""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Event
from time import perf_counter as monotonic
from types import MappingProxyType
import math


class ExecutionCancelled(RuntimeError):
    """The caller cancelled the assessment."""


class ExecutionDeadlineExceeded(RuntimeError):
    """An assessment or stage deadline expired."""


class ExecutionControl:
    """One assessment's cooperative control. Running callbacks must cooperate."""

    def __init__(self, timeout_seconds: float | None = None, *,
                 stage_timeouts: Mapping[str, float] | None = None):
        def valid(value):
            return type(value) in (float, int) and math.isfinite(value) and value > 0
        if timeout_seconds is not None and not valid(timeout_seconds):
            raise ValueError("timeout_seconds must be finite and positive")
        stages = dict(stage_timeouts or {})
        if any(not isinstance(k, str) or not k or not valid(v) for k, v in stages.items()):
            raise ValueError("stage_timeouts must map stage names to positive durations")
        self.stage_timeouts = MappingProxyType(stages)
        self.deadline = monotonic() + timeout_seconds if timeout_seconds is not None else None
        self._cancelled = Event()
        self._stage_deadline = ContextVar("component_d_stage_deadline", default=None)

    def cancel(self):
        self._cancelled.set()

    def remaining(self):
        deadlines = [d for d in (self.deadline, self._stage_deadline.get()) if d is not None]
        return min(deadlines) - monotonic() if deadlines else None

    def checkpoint(self):
        if self._cancelled.is_set():
            raise ExecutionCancelled("Assessment cancelled")
        remaining = self.remaining()
        if remaining is not None and remaining <= 0:
            raise ExecutionDeadlineExceeded("Assessment or stage deadline exceeded")

    def wait(self, seconds):
        target = monotonic() + max(0, seconds)
        while True:
            self.checkpoint()
            delay = target - monotonic()
            if delay <= 0:
                return
            remaining = self.remaining()
            self._cancelled.wait(min(delay, remaining) if remaining is not None else delay)

    @contextmanager
    def stage(self, name):
        self.checkpoint()
        duration = self.stage_timeouts.get(name)
        prior = self._stage_deadline.get()
        deadline = monotonic() + duration if duration is not None else prior
        if prior is not None and deadline is not None:
            deadline = min(prior, deadline)
        token = self._stage_deadline.set(deadline)
        try:
            yield
            self.checkpoint()
        finally:
            self._stage_deadline.reset(token)
