"""Cross-stage regressions for D-01 and D-02."""
from dataclasses import replace

from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk, EvidenceInput, EvidenceStatus, ProcessingStatus
from component_d.pipeline import assess, assess_component_c
from component_d.stages.evidence_models import SourceRecord, SupportJudgment
from component_d.stages.stage1_validation import ValidationCompleteness, validate_candidates


def chunk(id, doc, text, **kw):
    return CandidateChunk(chunk_id=id, document_id=doc, document_version="v1", text=text, **kw)


def run(chunks, *, config=None, resolver=None, query="sick days"):
    registry = {(c.document_id, c.document_version): SourceRecord(
        document_id=c.document_id, document_version=c.document_version, authority_level="approved")
        for c in chunks}
    return assess(EvidenceInput(request_id="r", original_query=query, candidates=tuple(chunks)),
                  config or ComponentDConfig(), relevance_scorer=lambda *_: 1,
                  parent_resolver=resolver, source_registry=registry,
                  support_verifier=lambda a, c: SupportJudgment(
                      status="supported", confidence=1, quote=c.text))


def parent_config(**kw):
    return replace(ComponentDConfig(), enable_parent_expansion=True, adaptive_top_k=False, **kw)


def test_parent_outside_ranked_pool_contradicts_child():
    child = chunk("c", "d", "Employees receive 10 sick days.", parent_id="p")
    parent = chunk("p", "d", "Employees receive 12 sick days.")
    result = run([child], config=parent_config(), resolver=lambda _: parent)
    assert result.processing_status is ProcessingStatus.OK
    assert any({c["left_id"], c["right_id"]} == {"c", "p"} for c in result.conflicts)
    assert result.evidence_status is EvidenceStatus.INSUFFICIENT


def test_parent_contradicts_another_document():
    child = chunk("c", "d", "Employees receive sick days.", parent_id="p")
    other = chunk("o", "other", "Employees receive 10 sick days.")
    parent = chunk("p", "d", "Employees receive 12 sick days.")
    result = run([child, other], config=parent_config(), resolver=lambda _: parent)
    assert any({c["left_id"], c["right_id"]} == {"p", "o"} for c in result.conflicts)
    assert result.evidence_status is EvidenceStatus.INSUFFICIENT


def test_existing_parent_is_not_compared_twice():
    child = chunk("c", "d", "Employees receive 10 sick days.", parent_id="p")
    parent = chunk("p", "d", "Employees receive 10 sick days per year.")
    result = run([child, parent], config=parent_config(), resolver=lambda _: parent)
    comparisons = result.decision_details["claim_comparisons"]
    assert len(comparisons) == 1
    assert {comparisons[0][s]["chunk_id"] for s in ("left", "right")} == {"c", "p"}


def test_parent_version_mismatch_is_processing_error():
    child = chunk("c", "d", "Employees receive 10 sick days.", parent_id="p")
    parent = chunk("p", "d", "Employees receive 12 sick days.").model_copy(update={"document_version": "v2"})
    result = run([child], config=parent_config(), resolver=lambda _: parent)
    assert result.processing_status is ProcessingStatus.ERROR
    assert result.error.stage == "selection"


def test_zero_and_exhausted_comparison_budgets_qualify_analysis():
    child = chunk("c", "d", "Employees receive 10 sick days.", parent_id="p")
    parent = chunk("p", "d", "Employees receive 10 sick days per year.")
    other = chunk("o", "other", "Employees receive sick days.")
    for budget in (0, 1):
        result = run([child, other], config=parent_config(max_claim_comparisons=budget), resolver=lambda _: parent)
        assert result.processing_status is ProcessingStatus.OK
        assert len(result.decision_details["claim_comparisons"]) == budget
        assert "conflict_comparisons_skipped" in result.decision_details["incomplete_reasons"]
        assert result.decision_details["analysis_incomplete"] is True
        assert result.evidence_status is not EvidenceStatus.SUFFICIENT


def test_material_rejection_qualifies_valid_support_and_explains_reason():
    payload = dict(query_id="r", original_query="sick days", status="completed", results=[
        dict(chunk_id="c", document_id="d", document_version="v1", text="Employees receive 10 sick days."),
        dict(chunk_id="bad", text="Employees receive 12 sick days.")])
    registry = {("d", "v1"): SourceRecord(document_id="d", document_version="v1", authority_level="approved")}
    result = assess_component_c(payload, source_registry=registry, relevance_scorer=lambda *_: 1,
        support_verifier=lambda a, c: SupportJudgment(status="supported", confidence=1, quote=c.text))
    assert result.processing_status is ProcessingStatus.OK
    assert result.citations[0].chunk_id == "c"
    assert result.evidence_status is EvidenceStatus.CONDITIONALLY_SUFFICIENT
    assert result.decision_details["validation_rejections"] == {"invalid_document_id": 1}
    assert "validation_rejected_evidence" in result.decision_details["incomplete_reasons"]
    assert "validation_rejected_evidence" in result.assessment_reason


def test_all_rejected_and_missing_mandatory_remain_insufficient():
    result = assess_component_c(dict(query_id="r", original_query="sick days", results=[{"text": "12 days"}]))
    assert result.evidence_status is EvidenceStatus.INSUFFICIENT
    assert result.decision_details["validation_completeness"] == "incomplete"
    result = run([chunk("c", "d", "Employees receive sick days.")], query="sick days; travel expenses")
    # Supply a verifier that cannot support the second requirement.
    registry = {("d", "v1"): SourceRecord(document_id="d", document_version="v1", authority_level="approved")}
    result = assess(EvidenceInput(request_id="r", original_query="sick days; travel expenses",
        candidates=(chunk("c", "d", "Employees receive sick days."),)), source_registry=registry,
        support_verifier=lambda a, c: SupportJudgment(status="supported", confidence=1, quote=c.text)
        if a.id == "q1" else SupportJudgment(status="unsupported", confidence=1))
    assert result.evidence_status is EvidenceStatus.INSUFFICIENT
    assert "missing_mandatory_requirements" in result.decision_details["hard_gate_failures"]


def test_optional_metadata_is_degraded_without_losing_evidence():
    raw = dict(chunk_id="c", document_id="d", document_version="v1", text="Employees receive sick days.", metadata=[])
    validated = validate_candidates([raw])
    assert validated.completeness is ValidationCompleteness.DEGRADED
    assert len(validated.accepted) == 1 and not validated.rejected
    registry = {("d", "v1"): SourceRecord(document_id="d", document_version="v1", authority_level="approved")}
    result = assess_component_c(dict(query_id="r", original_query="sick days", results=[raw]),
        source_registry=registry, relevance_scorer=lambda *_: 1,
        support_verifier=lambda a, c: SupportJudgment(status="supported", confidence=1, quote=c.text))
    assert result.evidence_status is EvidenceStatus.SUFFICIENT
    assert result.decision_details["validation_completeness"] == "degraded"
    assert result.decision_details["analysis_incomplete"] is False
    assert any(w.startswith("metadata:invalid_optional_omitted:") for w in result.warnings)


def test_complete_valid_input_remains_sufficient():
    result = run([chunk("c", "d", "Employees receive 10 sick days.")])
    assert result.evidence_status is EvidenceStatus.SUFFICIENT
    assert result.decision_details["validation_completeness"] == "complete"
    assert result.decision_details["incomplete_reasons"] == []
