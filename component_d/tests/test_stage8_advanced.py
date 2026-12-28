from dataclasses import replace

import pytest

from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk, EvidenceInput, EvidenceStatus, ProcessingStatus
from component_d.pipeline import assess
from component_d.stages.evidence_models import QueryAspect, SourceRecord, SupportJudgment


def run(query="alpha", **options):
    chunk = CandidateChunk(chunk_id="c", document_id="d", document_version="v1", text="Alpha is 10 days.")
    registry = {("d", "v1"): SourceRecord(document_id="d", document_version="v1", authority_level="approved")}
    return assess(EvidenceInput(request_id="r", original_query=query, candidates=(chunk,)),
                  source_registry=registry, support_verifier=lambda a, c: SupportJudgment(
                      status="supported" if a.text == "alpha" else "unknown",
                      confidence=1, quote=c.text if a.text == "alpha" else ""), **options)


def test_complete_decision_is_traceable_and_deterministic():
    a, b = run(), run()
    assert a.evidence_status is EvidenceStatus.SUFFICIENT
    assert a.decision_details["original_query"] == "alpha"
    assert a.decision_details["dimension_scores"] == b.decision_details["dimension_scores"]
    assert all(a.decision_details["hard_gate_results"].values())
    assert a.decision_details["supported_mandatory"] == ["q1"]
    assert a.decision_details["score_kind"] == "heuristic"


def test_missing_mandatory_overrides_maximum_score():
    result = run("alpha; beta", calibrator=lambda _: 1)
    assert result.evidence_status is EvidenceStatus.INSUFFICIENT
    assert result.decision_details["additional_evidence_needed"] == ["q2"]
    assert not result.decision_details["hard_gate_results"]["missing_mandatory_requirements"]


def test_optional_missing_does_not_block_sufficiency():
    result = run("alpha; optional: beta", calibrator=lambda _: 1)
    assert result.evidence_status is EvidenceStatus.SUFFICIENT


def test_budget_exhaustion_blocks_even_with_high_score():
    result = run("alpha; beta", config=replace(ComponentDConfig(), max_coverage_pairs=1), calibrator=lambda _: 1)
    assert result.evidence_status is EvidenceStatus.INSUFFICIENT
    assert "incomplete_mandatory_analysis" in result.decision_details["hard_gate_failures"]


def test_unresolved_dependencies_block():
    aspects = [QueryAspect(id="a", text="beta"), QueryAspect(id="b", text="alpha", dependencies=("a",))]
    result = run(query_requirements=aspects)
    assert result.evidence_status is EvidenceStatus.INSUFFICIENT
    assert result.decision_details["unresolved_dependencies"] == {"b": ("a",)}


def test_low_score_is_not_overridden_by_coverage():
    result = run(calibrator=lambda _: .1)
    assert result.processing_status is ProcessingStatus.OK
    assert result.evidence_status is EvidenceStatus.INSUFFICIENT
    assert not result.decision_details["missing_mandatory"]


def test_invalid_dimension_weights_rejected():
    with pytest.raises(ValueError, match="dimension weights"):
        replace(ComponentDConfig(), dimension_weights={"unknown": 1})
    with pytest.raises(ValueError, match="dimension weights"):
        replace(ComponentDConfig(), dimension_weights={"coverage": float("nan")})


def test_dimension_weighting_does_not_override_gates():
    result = run("alpha; beta", config=replace(ComponentDConfig(), dimension_weights={"relevance": 1}))
    assert result.evidence_status is EvidenceStatus.INSUFFICIENT
    assert result.decision_details["dimension_weights"] == {"relevance": 1}
