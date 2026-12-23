import json

import pytest
from pydantic import ValidationError

from component_d.adapters import accumulate_evidence, to_component_e_assessment_dict
from component_d.contracts import CitationRef, EvidencePackage, EvidenceStatus as S, ProcessingError, ProcessingStatus as P
from component_d.integration_contract import (
    AssessmentEnvelope, CRetrievalResult, RetrievalSnapshot, deserialize_assessment, deserialize_decision,
    deserialize_snapshot, project_decision, serialize_assessment, serialize_decision, serialize_snapshot,
)
from component_d.pipeline import assess
from component_d.export_contract_schemas import wire_schema
from component_d.stages.evidence_models import SupportJudgment


def item(id="c1", version="v1", text="Employees receive 10 days.", **updates):
    return {"chunk_id": id, "document_id": "policy", "document_version": version, "text": text,
            "page_number": 2, "parent_id": None, "section_path": ["Leave"], "sub_query_ids": ["q1"],
            "vector_score": .8, "keyword_score": 4.2, "fused_rank": 1,
            "provenance": {"source": "policy"}, "metadata": {}, **updates}


def result(status="completed", results=None, error=None):
    return {"query_id": "query-1", "original_query": "days", "retrieval_strategy": "hybrid",
            "status": status, "status_reason": None, "warnings": [], "results": results or [], "error": error}


def snapshot(payload, attempt=1):
    return RetrievalSnapshot(attempt=attempt, result=CRetrievalResult.model_validate(payload))


@pytest.mark.parametrize("payload", [
    result(results=[item()]), result("empty"), result("exhausted"),
    result("error", error={"code": "backend_failure", "message": "Unavailable", "retryable": True}),
])
def test_c_snapshot_roundtrip_and_status(payload):
    snap = snapshot(payload, 2)
    wire = serialize_snapshot(snap)
    assert serialize_snapshot(deserialize_snapshot(wire)) == wire
    request = deserialize_snapshot(wire).to_evidence_input()
    assert request.upstream_status == payload["status"] and request.attempt == 2
    if payload["error"]:
        assert request.upstream_error.retryable
        assert assess(request).processing_status is P.ERROR


def test_attempt_accumulation_retains_versions_signals_and_empty_outcome():
    first = snapshot(result(results=[item()]), 1).to_evidence_input()
    second = snapshot(result(results=[item(sub_query_ids=["q2"], vector_score=.4),
                                      item(version="v2", text="Employees receive 12 days.")]), 2).to_evidence_input()
    merged = accumulate_evidence(first, second)
    assert len(merged.candidates) == 2
    assert merged.candidates[0].signals.sub_query_ids == ("q1", "q2")
    assert [(o.attempt, o.signals.vector_score) for o in merged.candidates[0].retrieval_observations] == [(1, .8), (2, .4)]
    final = accumulate_evidence(merged, snapshot(result("exhausted"), 3).to_evidence_input())
    assert final.upstream_status == "completed" and final.latest_retrieval_status == "exhausted"
    assert len(final.candidates) == 2


def test_same_reference_with_conflicting_text_or_metadata_is_rejected():
    first = snapshot(result(results=[item()])).to_evidence_input()
    for changed in (item(text="Changed."), item(metadata={"edition": "other"})):
        second = snapshot(result(results=[changed]), 2).to_evidence_input()
        with pytest.raises(ValueError, match="Conflicting content"):
            accumulate_evidence(first, second)


def test_full_assessment_and_projection_preserve_rich_fields():
    package = EvidencePackage(request_id="query-1", processing_status=P.OK,
        evidence_status=S.CONDITIONALLY_SUFFICIENT, packed_context="context",
        citations=(CitationRef(chunk_id="c1", document_id="d", document_version="v1"),
                   CitationRef(chunk_id="c1", document_id="d", document_version="v2")),
        missing_information=("q2",), conflicts=({"left_version": "v1", "right_version": "v2"},),
        coverage_summary={"covered": ["q1"]}, provenance_summary={"sources": [{"document_id": "d"}]},
        token_usage={"context": 12}, warnings=("limited",), overall_score=.7,
        assessment_reason="qualified", decision_details={"analysis_incomplete": True})
    envelope = AssessmentEnvelope(assessment_id="query-1/attempt-2", package=package)
    wire = serialize_assessment(envelope)
    decoded = deserialize_assessment(wire)
    assert decoded.package == package
    assert serialize_assessment(decoded) == wire
    decision = project_decision(decoded)
    assert decision.evidence_status is S.CONDITIONALLY_SUFFICIENT
    assert len(decision.citations) == 2 and decision.analysis_incomplete is True
    assert deserialize_decision(serialize_decision(decision)) == decision
    with pytest.raises(ValueError, match="full package"):
        to_component_e_assessment_dict(package)


def test_processing_error_roundtrip_is_not_insufficiency():
    package = EvidencePackage(request_id="q", processing_status=P.ERROR,
                              error=ProcessingError(code="timeout", message="Timed out", stage="reranking",
                                                    retryable=True))
    decoded = deserialize_assessment(serialize_assessment(AssessmentEnvelope(assessment_id="a", package=package)))
    decision = deserialize_decision(serialize_decision(project_decision(decoded)))
    assert decision.processing_status is P.ERROR and decision.evidence_status is None
    assert decision.error.retryable


def test_versions_unknown_fields_duplicate_keys_and_non_json_values_fail():
    envelope = AssessmentEnvelope(assessment_id="a", package=EvidencePackage(
        request_id="q", processing_status=P.OK, evidence_status=S.INSUFFICIENT))
    wire = serialize_assessment(envelope)
    data = json.loads(wire)
    with pytest.raises(ValueError, match="Unsupported"):
        deserialize_assessment(json.dumps({**data, "schema_version": "future.v2"}))
    data["package"]["unexpected"] = "must not be lost"
    with pytest.raises(ValueError):
        deserialize_assessment(json.dumps(data))
    with pytest.raises(ValueError, match="Duplicate"):
        deserialize_assessment('{"schema_version":"x","schema_version":"y"}')
    with pytest.raises(ValueError, match="Non-finite"):
        deserialize_assessment('{"schema_version":"component-d.assessment.v1","x":NaN}')
    invalid = envelope.model_copy(update={"package": envelope.package.model_copy(
        update={"decision_details": {"bad": {1, 2}}})})
    with pytest.raises(ValueError, match="Unsupported wire"):
        serialize_assessment(invalid)
    with pytest.raises(ValidationError):
        snapshot(result(results=[{**item(), "new_field": "not silently dropped"}]))


def test_contradictions_and_missing_requirements_survive_full_contract():
    first = snapshot(result(results=[item(), item(id="c2", version="v2", text="Employees receive 12 days.")]))
    package = assess(first.to_evidence_input(), support_verifier=lambda a, c:
        SupportJudgment(status="supported", confidence=1, quote=c.text))
    decoded = deserialize_assessment(serialize_assessment(AssessmentEnvelope(assessment_id="a", package=package)))
    assert decoded.package.evidence_status is S.INSUFFICIENT
    assert decoded.package.conflicts
    assert decoded.package.coverage_summary == json.loads(json.dumps(package.coverage_summary))
    assert serialize_assessment(decoded) == serialize_assessment(AssessmentEnvelope(assessment_id="a", package=package))


def test_attempt_order_and_terminal_error_are_explicit():
    first = snapshot(result(results=[item()]), 2).to_evidence_input()
    with pytest.raises(ValueError, match="out of order"):
        accumulate_evidence(first, snapshot(result("empty"), 1).to_evidence_input())
    failed = snapshot(result("error", error={"code": "timeout", "message": "Timed out", "retryable": True}),
                      3).to_evidence_input()
    merged = accumulate_evidence(first, failed)
    assert merged.candidates and merged.upstream_status == "error"
    assert assess(merged).processing_status is P.ERROR


def test_wire_schemas_require_version_and_reject_extra_fields():
    for model in (AssessmentEnvelope, RetrievalSnapshot, type(project_decision(AssessmentEnvelope(
            assessment_id="a", package=EvidencePackage(request_id="q", processing_status=P.OK,
                                                       evidence_status=S.INSUFFICIENT))))):
        schema = wire_schema(model)
        assert "schema_version" in schema["required"]
        assert schema["additionalProperties"] is False
