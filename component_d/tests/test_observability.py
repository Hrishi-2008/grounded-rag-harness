from dataclasses import replace

from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk, EvidenceInput, ProcessingStatus
from component_d.pipeline import assess
from component_d.stages.evidence_models import SupportJudgment


def request():
    return EvidenceInput(request_id="private-request", original_query="private query", candidates=(
        CandidateChunk(chunk_id="c", document_id="d", text="Private document says 10 days."),))


def support(a, c):
    return SupportJudgment(status="supported", confidence=1, quote=c.text)


def test_trace_is_correlated_and_does_not_include_source_text():
    events = []
    config = replace(ComponentDConfig(), enable_observability=True, require_registered_sources=False)
    result = assess(request(), config, support_verifier=support, trace_sink=events.append)
    assert result.processing_status is ProcessingStatus.OK
    trace = result.decision_details["observability"]
    assert events and events[0]["event"] == "pipeline_start"
    assert events[-1]["event"] == "pipeline_complete"
    assert {e["pipeline_execution_id"] for e in events} == {trace["pipeline_execution_id"]}
    assert {e["query_id"] for e in events} == {trace["query_id"]}
    assert {"validation", "reranking", "selection", "authority", "conflicts", "coverage", "context", "packaging"} <= trace["stage_summaries"].keys()
    assert "Private document" not in repr(events)
    assert "private query" not in repr(events) and "private-request" not in repr(events)


def test_sink_failure_and_event_cap_do_not_change_decision():
    def broken(_):
        raise RuntimeError("sink unavailable")
    base = replace(ComponentDConfig(), require_registered_sources=False)
    plain = assess(request(), base, support_verifier=support)
    observed = assess(request(), replace(base, enable_observability=True, trace_max_events=3),
                      support_verifier=support, trace_sink=broken)
    assert (plain.evidence_status, plain.citations, plain.packed_context, plain.coverage_summary) == (
        observed.evidence_status, observed.citations, observed.packed_context, observed.coverage_summary)
    trace = observed.decision_details["observability"]
    assert len(trace["events"]) == 3 and trace["events_dropped"] > 0
    assert trace["sink_failures"] == 3


def test_failure_classification_and_completion():
    events = []
    req = request().model_copy(update={"original_query": ""})
    result = assess(req, replace(ComponentDConfig(), enable_observability=True), trace_sink=events.append)
    assert result.processing_status is ProcessingStatus.ERROR
    assert result.decision_details["error_category"] == "validation"
    assert any(e.get("error_category") == "validation" for e in events)
    assert events[-1]["event"] == "pipeline_complete"


def test_disabled_instrumentation_never_calls_sink():
    events = []
    result = assess(request(), trace_sink=events.append)
    assert not events and "observability" not in result.decision_details
