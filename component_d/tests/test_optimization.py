import time
from dataclasses import replace
from threading import Lock

import pytest

from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk, EvidenceInput
from component_d.optimization import OptimizationRuntime, TransientProviderError
from component_d.pipeline import assess


class Clock:
    def __init__(self):
        self.now = 0.0

    def read(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def test_cache_ttl_eviction_and_disabled_mode():
    clock = Clock()
    config = replace(ComponentDConfig(), cache_ttl_seconds=2, cache_max_entries=1)
    runtime = OptimizationRuntime(config, clock=clock.read, sleep=clock.sleep)
    calls = []

    def get(key):
        return runtime.call("model", lambda: calls.append(key) or key, cache_key=key)

    assert get("a") == get("a") == "a"
    get("b")
    get("a")
    clock.sleep(3)
    get("a")
    assert calls == ["a", "b", "a", "a"]
    assert runtime.metrics()["model"]["cache_hits"] == 1
    disabled = OptimizationRuntime(replace(config, enable_cache=False))
    assert disabled.call("m", lambda: 1, cache_key="a") == 1
    assert disabled.call("m", lambda: 2, cache_key="a") == 2


def test_retry_only_transient_failures_and_respect_limit():
    clock = Clock()
    runtime = OptimizationRuntime(replace(ComponentDConfig(), max_retries=2), clock=clock.read, sleep=clock.sleep)
    attempts = []

    def transient():
        attempts.append(1)
        if len(attempts) < 3:
            raise TransientProviderError("temporary")
        return "ok"

    assert runtime.call("model", transient) == "ok"
    assert len(attempts) == 3
    assert runtime.metrics()["model"]["retries"] == 2
    with pytest.raises(ValueError):
        runtime.call("model", lambda: (_ for _ in ()).throw(ValueError("invalid")))
    assert runtime.metrics()["model"]["retries"] == 2


def test_rate_limit_and_retry_exhaustion():
    clock = Clock()
    runtime = OptimizationRuntime(replace(ComponentDConfig(), max_requests_per_second=2, max_retries=0),
                                  clock=clock.read, sleep=clock.sleep)
    runtime.call("model", lambda: 1)
    runtime.call("model", lambda: 2)
    assert clock.now == 0.5
    with pytest.raises(TimeoutError):
        runtime.call("model", lambda: (_ for _ in ()).throw(TimeoutError()))
    assert runtime.metrics()["model"]["throttles"] == 2
    assert runtime.metrics()["model"]["errors"] == 1


def test_parallel_work_is_bounded_and_ordered():
    runtime = OptimizationRuntime(replace(ComponentDConfig(), max_parallel_workers=2))
    lock = Lock()
    active, peak = 0, 0

    def work(i):
        def run():
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.01)
            with lock:
                active -= 1
            return i
        return run

    assert runtime.parallel([work(i) for i in range(6)]) == tuple(range(6))
    assert peak <= 2


def test_pipeline_emits_stage_metrics():
    request = EvidenceInput(request_id="r", original_query="days", candidates=(
        CandidateChunk(chunk_id="c", document_id="d", text="Employees receive ten days."),))
    result = assess(request)
    metrics = result.decision_details["execution_metrics"]
    assert metrics["validation"]["stage_calls"] == 1
    assert metrics["reranker"]["provider_calls"] == 1
    assert metrics["token_count"]["cache_hits"] > 0


def test_shared_limits_apply_across_assessments():
    from component_d.optimization import ExecutionLimits
    clock = Clock()
    config = replace(ComponentDConfig(), provider_rate_limits={"reranker": 2})
    limits = ExecutionLimits(config, clock=clock.read, sleep=clock.sleep)
    first = OptimizationRuntime(config, clock=clock.read, sleep=clock.sleep, limits=limits)
    second = OptimizationRuntime(config, clock=clock.read, sleep=clock.sleep, limits=limits)
    first.call("reranker", lambda: 1)
    second.call("reranker", lambda: 2)
    assert clock.now == 0.5
    assert second.metrics()["reranker"]["throttles"] == 1


@pytest.mark.parametrize("field", ["max_retries", "max_parallel_workers", "rerank_batch_size"])
def test_non_integer_limits_are_rejected(field):
    with pytest.raises(ValueError, match=field):
        replace(ComponentDConfig(), **{field: 1.5})
