"""Bounded, observable execution for independent evidence-processing work."""
from __future__ import annotations

import random
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from contextvars import copy_context
from threading import BoundedSemaphore, Lock, get_ident
from typing import TypeVar

from ..config import ComponentDConfig
from .control import ExecutionCancelled, ExecutionDeadlineExceeded

T = TypeVar("T")


class TransientProviderError(RuntimeError):
    """An idempotent provider operation may be retried."""


class ProviderLimitError(RuntimeError):
    """Provider capacity was unavailable within the configured wait limit."""


class ExecutionLimits:
    """Shareable concurrency and request-rate limits for provider operations."""

    def __init__(self, config: ComponentDConfig, *, clock=time.monotonic, sleep=time.sleep) -> None:
        self.clock, self.sleep = clock, sleep
        self.global_rate = config.max_requests_per_second
        self.wait_timeout = config.provider_slot_timeout_seconds
        self.stage_rates = dict(config.provider_rate_limits)
        self._slots = BoundedSemaphore(config.max_parallel_workers)
        self._lock = Lock()
        self._next: dict[tuple[str, ...], float] = {}

    @contextmanager
    def slot(self, stage: str, control=None):
        if control:
            until = time.monotonic() + self.wait_timeout
            while True:
                control.checkpoint()
                if self._slots.acquire(timeout=min(.05, max(0, until - time.monotonic()))):
                    break
                if time.monotonic() >= until:
                    raise ProviderLimitError("Provider concurrency wait exceeded")
        elif not self._slots.acquire(timeout=self.wait_timeout):
            raise ProviderLimitError("Provider concurrency wait exceeded")
        try:
            with self._lock:
                now = self.clock()
                rates = [(("global",), self.global_rate), (("stage", stage), self.stage_rates.get(stage, 0))]
                active = [(name, rate) for name, rate in rates if rate]
                scheduled = max([now, *(self._next.get(name, now) for name, _ in active)])
                if scheduled - now > self.wait_timeout:
                    raise ProviderLimitError("Provider rate wait exceeded")
                for name, rate in active:
                    self._next[name] = scheduled + 1 / rate
            delay = max(0, scheduled - now)
            if delay:
                control.wait(delay) if control else self.sleep(delay)
            if control:
                control.checkpoint()
            yield delay
        finally:
            self._slots.release()


class OptimizationRuntime:
    """One assessment's cache, provider limits, retry policy and metrics.

    Cache entries never outlive this runtime. Provider calls must be
    idempotent and enforce their own I/O timeouts.
    """

    def __init__(self, config: ComponentDConfig, *, clock=time.perf_counter, sleep=time.sleep,
                 limits: ExecutionLimits | None = None, observer=None, control=None) -> None:
        self.config, self.clock, self.sleep = config, clock, sleep
        self.observer = observer
        self.control = control
        self._lock = Lock()
        self.limits = limits or ExecutionLimits(config, clock=clock, sleep=sleep)
        self._cache: OrderedDict[Hashable, tuple[float, object]] = OrderedDict()
        self._inflight: dict[Hashable, tuple[Future, int]] = {}
        self._metrics: dict[str, dict[str, float]] = {}

    def _record(self, stage: str, metric: str, amount: float = 1) -> None:
        with self._lock:
            metrics = self._metrics.setdefault(stage, {})
            metrics[metric] = metrics.get(metric, 0) + amount
        if self.observer and stage != "token_count" and metric in (
                "cache_hits", "cache_misses", "coalesced_waits", "retries", "errors",
                "throttles", "provider_attempts", "timeouts", "rate_limit_errors", "retry_exhaustions"):
            self.observer.emit("provider_" + metric, stage, count=amount)

    def metrics(self) -> dict[str, dict[str, float]]:
        with self._lock:
            return {name: dict(values) for name, values in self._metrics.items()}

    def event(self, stage: str, metric: str) -> None:
        self._record(stage, metric)

    def measure(self, stage: str, operation: Callable[[], T]) -> T:
        started = self.clock()
        status = "ok"
        span_id = self.observer.span_id(stage) if self.observer else None
        if self.observer:
            self.observer.emit("stage_start", stage, stage_execution_id=span_id)
        try:
            with self.control.stage(stage) if self.control else nullcontext():
                return operation()
        except BaseException:
            status = "error"
            raise
        finally:
            self._record(stage, "stage_calls")
            self._record(stage, "stage_seconds", max(0, self.clock() - started))
            if self.observer:
                self.observer.emit("stage_complete", stage, status=status,
                                   duration_seconds=max(0, self.clock() - started), stage_execution_id=span_id)

    def call(self, stage: str, operation: Callable[[], T], *, cache_key: Hashable | None = None) -> T:
        if self.control:
            self.control.checkpoint()
        key = (stage, cache_key) if cache_key is not None and self.config.enable_cache else None
        leader = None
        waiter = None
        if key is not None:
            with self._lock:
                entry = self._cache.get(key)
                if entry and entry[0] > self.clock():
                    self._cache.move_to_end(key)
                    hit, value = True, entry[1]
                else:
                    self._cache.pop(key, None)
                    hit, value = False, None
                    pending = self._inflight.get(key)
                    if pending:
                        if pending[1] == get_ident():
                            raise RuntimeError("Recursive call for the same cache key")
                        waiter = pending[0]
                    elif self.config.cache_ttl_seconds > 0 and len(self._inflight) < self.config.cache_max_entries:
                        leader = Future()
                        self._inflight[key] = (leader, get_ident())
            self._record(stage, "cache_hits" if hit else "cache_misses")
            if hit:
                return value
            if waiter is not None:
                self._record(stage, "coalesced_waits")
                return self._await(waiter)
        started = self.clock()
        try:
            for attempt in range(self.config.max_retries + 1):
                try:
                    if self.control:
                        self.control.checkpoint()
                    with self.limits.slot(stage, self.control) as delay:
                        if delay:
                            self._record(stage, "throttles")
                        self._record(stage, "provider_attempts")
                        result = operation()
                        if self.control:
                            self.control.checkpoint()
                    break
                except (ExecutionCancelled, ExecutionDeadlineExceeded):
                    raise
                except (TransientProviderError, TimeoutError, ConnectionError):
                    if attempt == self.config.max_retries:
                        self._record(stage, "retry_exhaustions")
                        raise
                    self._record(stage, "retries")
                    delay = min(60.0, self.config.retry_backoff_seconds * 2**min(attempt, 10))
                    delay *= random.uniform(0.5, 1.0)
                    self.control.wait(delay) if self.control else self.sleep(delay)
            if key is not None and self.config.cache_ttl_seconds > 0:
                with self._lock:
                    self._cache[key] = (self.clock() + self.config.cache_ttl_seconds, result)
                    self._cache.move_to_end(key)
                    while len(self._cache) > self.config.cache_max_entries:
                        self._cache.popitem(last=False)
            if leader is not None:
                leader.set_result(result)
            return result
        except BaseException as exc:
            if leader is not None:
                leader.set_exception(exc)
            if isinstance(exc, TimeoutError):
                self._record(stage, "timeouts")
            if isinstance(exc, ProviderLimitError):
                self._record(stage, "rate_limit_errors")
            if isinstance(exc, ExecutionCancelled):
                self._record(stage, "cancelled")
            if isinstance(exc, ExecutionDeadlineExceeded):
                self._record(stage, "deadline_exceeded")
            self._record(stage, "errors")
            raise
        finally:
            if leader is not None:
                with self._lock:
                    self._inflight.pop(key, None)
            self._record(stage, "provider_calls")
            self._record(stage, "provider_seconds", max(0, self.clock() - started))

    def _await(self, future):
        if not self.control:
            return future.result()
        while not future.done():
            self.control.checkpoint()
            try:
                result = future.result(timeout=.05)
                self.control.checkpoint()
                return result
            except TimeoutError:
                if future.done():
                    return future.result()
        self.control.checkpoint()
        return future.result()

    def parallel(self, operations: Sequence[Callable[[], T]]) -> tuple[T, ...]:
        if self.control:
            self.control.checkpoint()
        if not self.config.enable_parallel_processing or self.config.max_parallel_workers == 1:
            results = []
            for operation in operations:
                if self.control:
                    self.control.checkpoint()
                results.append(operation())
            return tuple(results)
        executor = ThreadPoolExecutor(max_workers=self.config.max_parallel_workers)
        pending = []
        try:
            results = []
            width = self.config.max_parallel_workers
            for start in range(0, len(operations), width):
                if self.control:
                    self.control.checkpoint()
                pending = [executor.submit(copy_context().run, operation) for operation in operations[start:start + width]]
                results.extend(self._await(future) for future in pending)
            return tuple(results)
        finally:
            for future in pending:
                future.cancel()
            executor.shutdown(wait=not bool(self.control), cancel_futures=True)
