from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
from time import monotonic, sleep

import pytest

from component_d.config import ComponentDConfig
from component_d.optimization import OptimizationRuntime
from component_d.optimization.runtime import ProviderLimitError


def test_concurrent_identical_calls_are_coalesced():
    runtime = OptimizationRuntime(ComponentDConfig())
    entered, release = Event(), Event()
    calls = []

    def operation():
        calls.append(1)
        entered.set()
        assert release.wait(5)
        return "value"

    with ThreadPoolExecutor(max_workers=4) as executor:
        first = executor.submit(runtime.call, "model", operation, cache_key=("v1", "query"))
        assert entered.wait(5)
        rest = [executor.submit(runtime.call, "model", operation, cache_key=("v1", "query")) for _ in range(3)]
        deadline = monotonic() + 5
        while runtime.metrics()["model"].get("coalesced_waits", 0) < 3 and monotonic() < deadline:
            sleep(.001)
        release.set()
        assert [f.result() for f in [first, *rest]] == ["value"] * 4
    assert len(calls) == 1
    assert runtime.metrics()["model"]["coalesced_waits"] == 3
    assert runtime.call("model", lambda: "new", cache_key=("v2", "query")) == "new"


def test_failed_call_does_not_poison_cache():
    runtime = OptimizationRuntime(ComponentDConfig())
    with pytest.raises(ValueError):
        runtime.call("model", lambda: (_ for _ in ()).throw(ValueError("failed")), cache_key="x")
    assert runtime.call("model", lambda: 42, cache_key="x") == 42


def test_recursive_same_key_fails_without_deadlock():
    runtime = OptimizationRuntime(ComponentDConfig())
    with pytest.raises(RuntimeError, match="Recursive"):
        runtime.call("model", lambda: runtime.call("model", lambda: 1, cache_key="x"), cache_key="x")


def test_rate_wait_is_bounded_without_retrying():
    runtime = OptimizationRuntime(replace(ComponentDConfig(), max_requests_per_second=.01,
                                          provider_slot_timeout_seconds=.1))
    assert runtime.call("model", lambda: 1) == 1
    with pytest.raises(ProviderLimitError):
        runtime.call("model", lambda: 2)
    assert runtime.metrics()["model"].get("retries", 0) == 0
    assert runtime.metrics()["model"]["provider_attempts"] == 1


@pytest.mark.parametrize("value", [0, -1, float("nan"), float("inf")])
def test_invalid_wait_limits(value):
    with pytest.raises(ValueError, match="provider_slot_timeout_seconds"):
        replace(ComponentDConfig(), provider_slot_timeout_seconds=value)
