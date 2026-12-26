from dataclasses import dataclass, replace

import pytest

from component_d.adapters import to_component_e_assessment_dict
from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk, EvidenceInput, EvidenceStatus, ProcessingStatus
from component_d.pipeline import assess, assess_component_c
from component_d.stages.evidence_models import SourceRecord, SupportJudgment


def support(aspect, chunk):
    answers = {"alpha": "Alpha is 1.", "beta": "Beta is 2.", "gamma": "Gamma is 3.",
               "delta": "Delta is 4."}
    quote = answers.get(aspect.text)
    if quote and quote in chunk.text:
        return SupportJudgment(status="supported", confidence=1, quote=quote)
    return SupportJudgment(status="unsupported", confidence=1)


def registry():
    return {("d", "v1"): SourceRecord(document_id="d", document_version="v1", authority_level="approved")}


def request(query, text="Alpha is 1. Beta is 2. Gamma is 3. Delta is 4."):
    return EvidenceInput(request_id="r", original_query=query, candidates=(
        CandidateChunk(chunk_id="c", document_id="d", document_version="v1", text=text),))


def test_missing_mandatory_overrides_high_score_and_calibration():
    result = assess(request("alpha; beta; gamma; delta; epsilon"), support_verifier=support,
                    source_registry=registry(), calibrator=lambda _: 1)
    assert result.evidence_status is EvidenceStatus.INSUFFICIENT
    assert "missing_mandatory_requirements" in result.decision_details["hard_gate_failures"]
    assert result.overall_score == 1


def test_registered_support_and_unknown_source_gate():
    good = assess(request("alpha"), support_verifier=support, source_registry=registry())
    assert good.evidence_status is EvidenceStatus.SUFFICIENT
    unknown = assess(request("alpha"), support_verifier=support)
    assert unknown.evidence_status is EvidenceStatus.INSUFFICIENT
    assert "source_requirements_unmet" in unknown.decision_details["hard_gate_failures"]


def test_invalid_calibrator_is_processing_failure():
    result = assess(request("alpha"), support_verifier=support, source_registry=registry(),
                    calibrator=lambda _: float("nan"))
    assert result.processing_status is ProcessingStatus.ERROR
    assert result.error.stage == "packaging"


def test_upstream_error_without_detail_is_processing_failure():
    result = assess(EvidenceInput(request_id="r", original_query="alpha", upstream_status="error"))
    assert result.processing_status is ProcessingStatus.ERROR
    assert result.error.code == "upstream_error"


def test_c_envelope_isolates_bad_records_and_e_mapping_matches_fixture():
    payload = {"query_id": "r", "original_query": "alpha", "retrieval_strategy": "hybrid",
               "status": "completed", "results": [
                   {"chunk_id": "bad", "text": "missing document"},
                   {"chunk_id": "c", "document_id": "d", "document_version": "v1",
                    "text": "Alpha is 1.", "fused_rank": 1}]}
    result = assess_component_c(payload, support_verifier=support, source_registry=registry())
    assert result.evidence_status is EvidenceStatus.CONDITIONALLY_SUFFICIENT
    assert "validation:rejected:1" in result.warnings
    assert result.decision_details["analysis_incomplete"] is True
    assert result.decision_details["validation_completeness"] == "incomplete"

    @dataclass
    class Assessment:
        status: str
        reference: str = ""
        value: str = ""
        missing: tuple[str, ...] = ()

    with pytest.raises(ValueError, match="full package"):
        to_component_e_assessment_dict(result)
    mapped = Assessment(**to_component_e_assessment_dict(result, allow_lossy=True))
    assert mapped.status == "insufficient"


def test_e_mapping_requires_explicit_lossy_policy():
    result = assess(request("alpha"), support_verifier=support)
    conditional = result.model_copy(update={"evidence_status": EvidenceStatus.CONDITIONALLY_SUFFICIENT})
    with pytest.raises(ValueError, match="full package"):
        to_component_e_assessment_dict(conditional)
    mapped = to_component_e_assessment_dict(conditional, allow_lossy=True)
    assert mapped["status"] == "insufficient"
