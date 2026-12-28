from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event
from time import sleep

import pytest

from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk, EvidenceInput, ProcessingStatus
from component_d.optimization import (ExecutionCancelled, ExecutionControl, ExecutionDeadlineExceeded,
                                      OptimizationRuntime, TransientProviderError)
from component_d.pipeline import assess
from component_d.stages.evidence_models import SupportJudgment


def request():
    return EvidenceInput(request_id="r", original_query="leave", candidates=(
        CandidateChunk(chunk_id="c", document_id="d", text="Employees receive 10 days of leave."),))


def test_cancelled_pipeline_returns_processing_error():
    control = ExecutionControl()
    control.cancel()
    result = assess(request(), execution_control=control)
    assert result.processing_status is ProcessingStatus.ERROR
    assert result.error.code == "execution_cancelled" and result.evidence_status is None


def test_stage_deadline_interrupts_cooperative_wait():
    control = ExecutionControl(stage_timeouts={"validation": .02})
    runtime = OptimizationRuntime(ComponentDConfig(), control=control)
    with pytest.raises(ExecutionDeadlineExceeded):
        runtime.measure("validation", lambda: control.wait(5))
    assert runtime.measure("other", lambda: 1) == 1


def test_cancel_during_retry_does_not_retry_again():
    control = ExecutionControl()
    runtime = OptimizationRuntime(replace(ComponentDConfig(), retry_backoff_seconds=10), control=control)
    entered = Event()
    calls = []
    def provider():
        calls.append(1)
        entered.set()
        raise TransientProviderError()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(runtime.call, "model", provider)
        assert entered.wait(2)
        control.cancel()
        with pytest.raises(ExecutionCancelled):
            future.result(timeout=2)
    assert len(calls) == 1


def test_parallel_cancellation_does_not_wait_for_uncooperative_callback():
    control = ExecutionControl()
    runtime = OptimizationRuntime(ComponentDConfig(), control=control)
    entered, release = Event(), Event()
    def provider():
        entered.set()
        release.wait(5)
        return 1
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(runtime.parallel, [provider])
        try:
            assert entered.wait(2)
            control.cancel()
            with pytest.raises(ExecutionCancelled):
                future.result(timeout=2)
        finally:
            release.set()


def test_deadline_does_not_publish_or_cache_late_result():
    control = ExecutionControl(timeout_seconds=.01)
    runtime = OptimizationRuntime(ComponentDConfig(), control=control)
    with pytest.raises(ExecutionDeadlineExceeded):
        runtime.call("model", lambda: sleep(.03) or "late", cache_key="k")
    assert not runtime._cache


def test_pipeline_deadline_discards_late_provider_result():
    control = ExecutionControl(timeout_seconds=.01)
    def slow(*_):
        sleep(.03)
        return 1
    result = assess(request(), relevance_scorer=slow, execution_control=control)
    assert result.processing_status is ProcessingStatus.ERROR
    assert result.error.code == "deadline_exceeded"
    assert not result.citations and result.evidence_status is None


def test_concurrent_assessments_preserve_evidence_outputs():
    config = replace(ComponentDConfig(), require_registered_sources=False)
    def run(_):
        return assess(request(), config, execution_control=ExecutionControl(timeout_seconds=5),
            support_verifier=lambda a, c: SupportJudgment(status="supported", confidence=1, quote=c.text))
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(run, range(20)))
    assert all(r.processing_status is ProcessingStatus.OK for r in results)
    reference = results[0]
    assert all((r.evidence_status, r.citations, r.packed_context, r.coverage_summary) ==
               (reference.evidence_status, reference.citations, reference.packed_context, reference.coverage_summary)
               for r in results)


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
def test_invalid_deadlines_rejected(timeout):
    with pytest.raises(ValueError):
        ExecutionControl(timeout_seconds=timeout)
