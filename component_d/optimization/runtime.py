"""Bounded, observable execution for independent evidence-processing work."""
from __future__ import annotations

import random
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import BoundedSemaphore, Lock
from typing import TypeVar

from ..config import ComponentDConfig

T = TypeVar("T")


class TransientProviderError(RuntimeError):
    """An idempotent provider operation may be retried."""


class ExecutionLimits:
    """Shareable concurrency and request-rate limits for provider operations."""

    def __init__(self, config: ComponentDConfig, *, clock=time.monotonic, sleep=time.sleep) -> None:
        self.clock, self.sleep = clock, sleep
        self.global_rate = config.max_requests_per_second
        self.stage_rates = dict(config.provider_rate_limits)
        self._slots = BoundedSemaphore(config.max_parallel_workers)
        self._lock = Lock()
        self._next: dict[str, float] = {}

    @contextmanager
    def slot(self, stage: str):
        with self._slots:
            with self._lock:
                now = self.clock()
                rates = [("global", self.global_rate), (stage, self.stage_rates.get(stage, 0))]
                active = [(name, rate) for name, rate in rates if rate]
                scheduled = max([now, *(self._next.get(name, now) for name, _ in active)])
                for name, rate in active:
                    self._next[name] = scheduled + 1 / rate
            delay = max(0, scheduled - now)
            if delay:
                self.sleep(delay)
            yield delay


class OptimizationRuntime:
    """One assessment's cache, provider limits, retry policy and metrics.

    Cache entries never outlive this runtime. Provider calls must be
    idempotent and enforce their own I/O timeouts.
    """

    def __init__(self, config: ComponentDConfig, *, clock=time.monotonic, sleep=time.sleep,
                 limits: ExecutionLimits | None = None) -> None:
        self.config, self.clock, self.sleep = config, clock, sleep
        self._lock = Lock()
        self.limits = limits or ExecutionLimits(config, clock=clock, sleep=sleep)
        self._cache: OrderedDict[Hashable, tuple[float, object]] = OrderedDict()
        self._metrics: dict[str, dict[str, float]] = {}

    def _record(self, stage: str, metric: str, amount: float = 1) -> None:
        with self._lock:
            metrics = self._metrics.setdefault(stage, {})
            metrics[metric] = metrics.get(metric, 0) + amount

    def metrics(self) -> dict[str, dict[str, float]]:
        with self._lock:
            return {name: dict(values) for name, values in self._metrics.items()}

    def event(self, stage: str, metric: str) -> None:
        self._record(stage, metric)

    def measure(self, stage: str, operation: Callable[[], T]) -> T:
        started = self.clock()
        try:
            return operation()
        finally:
            self._record(stage, "stage_calls")
            self._record(stage, "stage_seconds", max(0, self.clock() - started))

    def call(self, stage: str, operation: Callable[[], T], *, cache_key: Hashable | None = None) -> T:
        key = (stage, cache_key) if cache_key is not None and self.config.enable_cache else None
        if key is not None:
            with self._lock:
                entry = self._cache.get(key)
                if entry and entry[0] > self.clock():
                    self._cache.move_to_end(key)
                    hit, value = True, entry[1]
                else:
                    self._cache.pop(key, None)
                    hit, value = False, None
            self._record(stage, "cache_hits" if hit else "cache_misses")
            if hit:
                return value
        started = self.clock()
        try:
            for attempt in range(self.config.max_retries + 1):
                try:
                    with self.limits.slot(stage) as delay:
                        if delay:
                            self._record(stage, "throttles")
                        result = operation()
                    break
                except (TransientProviderError, TimeoutError, ConnectionError):
                    if attempt == self.config.max_retries:
                        raise
                    self._record(stage, "retries")
                    delay = min(60.0, self.config.retry_backoff_seconds * 2**min(attempt, 10))
                    self.sleep(delay * random.uniform(0.5, 1.0))
            if key is not None and self.config.cache_ttl_seconds > 0:
                with self._lock:
                    self._cache[key] = (self.clock() + self.config.cache_ttl_seconds, result)
                    self._cache.move_to_end(key)
                    while len(self._cache) > self.config.cache_max_entries:
                        self._cache.popitem(last=False)
            return result
        except Exception:
            self._record(stage, "errors")
            raise
        finally:
            self._record(stage, "provider_calls")
            self._record(stage, "provider_seconds", max(0, self.clock() - started))

    def parallel(self, operations: Sequence[Callable[[], T]]) -> tuple[T, ...]:
        if not self.config.enable_parallel_processing or self.config.max_parallel_workers == 1:
            return tuple(operation() for operation in operations)
        with ThreadPoolExecutor(max_workers=self.config.max_parallel_workers) as executor:
            futures = [executor.submit(operation) for operation in operations]
            return tuple(future.result() for future in futures)
