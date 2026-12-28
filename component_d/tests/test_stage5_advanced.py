from dataclasses import replace

import pytest

from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk, EvidenceInput, EvidenceStatus, ProcessingStatus
from component_d.pipeline import assess
from component_d.stages.evidence_models import RankedEvidence, RelationScores, SupportJudgment
from component_d.stages.stage5_conflicts import analyze_evidence, literal_conflict, numeric_conflict


def item(doc, text, version="v1", **kwargs):
    chunk = CandidateChunk(chunk_id=doc, document_id=doc, document_version=version, text=text, **kwargs)
    return RankedEvidence(chunk=chunk, relevance=1, reranker_score=1, upstream_score=1)


@pytest.mark.parametrize(("left", "right", "expected"), [
    ("Employees receive 1 hour.", "Employees receive 60 minutes.", 0),
    ("Employees receive 1 hour.", "Employees receive 90 minutes.", 0.8),
    ("Employees receive 10 days.", "Employees receive 10 business days.", 0),
    ("Employees receive 10 days.", "Contractors receive 12 days.", 0),
    ("Employees receive 10 days in 2024.", "Employees receive 12 days in 2025.", 0),
    ("Employees receive at least 10 days.", "Employees receive at least 12 days.", 0),
    ("Policy version 1 is approved.", "Policy version 2 is approved.", 0),
    ("Policy date is 2024-01-01.", "Policy date is 2025-01-01.", 0),
    ("Employee receives leave.", "Employee does not receive leave.", 0.8),
    ("Employees are eligible if approved.", "Employees are not eligible unless approved.", 0),
    ("Employees are not only eligible.", "Employees are eligible.", 0),
])
def test_conservative_literal_rules(left, right, expected):
    assert literal_conflict(left, right) == expected
    assert literal_conflict(right, left) == expected


def test_extraction_preserves_spans_scope_and_units():
    text = "  If approved, employees receive 2 hours.\nEmployees may not travel in 2024."
    report = analyze_evidence([item("a", text)])
    first, second = report.claims
    assert (first.subject, first.predicate, first.condition) == ("employees", "receive", "if approved")
    assert [(q.value, q.unit) for q in first.quantities] == [("2", "hours")]
    assert second.negated and second.time_references == ("in 2024",)
    for claim in report.claims:
        assert text[claim.start_char:claim.end_char] == claim.text
        assert (claim.document_id, claim.document_version, claim.chunk_id) == ("a", "v1", "a")


def test_explicit_periods_are_informational_and_retained():
    report = analyze_evidence([item("a", "Employees receive 10 days in 2024."),
                               item("b", "Employees receive 12 days in 2025.")])
    conflict, = report.conflicts
    assert (conflict.classification, conflict.severity, conflict.material) == (
        "temporal_difference", "informational", False)
    assert conflict.left_claim.endswith("2024.") and conflict.right_claim.endswith("2025.")


def test_conditional_nli_conflict_is_not_an_established_contradiction():
    class NLI:
        def classify(self, pairs):
            return [RelationScores(entailment=0.05, contradiction=0.9, neutral=0.05) for _ in pairs]

    report = analyze_evidence([item("a", "Employees are eligible if approved."),
                               item("b", "Employees are not eligible unless approved.")], nli=NLI())
    assert not report.conflicts
    assert report.comparisons[0].relation == "insufficient"
    assert report.comparisons_unresolved == 1


@pytest.mark.parametrize("response", [
    [], [dict(entailment=0, contradiction=1, neutral=0)],
    [RelationScores(entailment=0.8, contradiction=0.8, neutral=0.1)],
])
def test_invalid_nli_fails_closed_or_marks_fallback_incomplete(response):
    class NLI:
        def classify(self, pairs):
            return response

    candidates = [item("a", "Employees receive 10 days."), item("b", "Employees receive 12 days.")]
    with pytest.raises(ValueError, match="NLI"):
        analyze_evidence(candidates, nli=NLI())
    cfg = replace(ComponentDConfig(), nli_failure_mode="incomplete")
    report = analyze_evidence(candidates, cfg, nli=NLI())
    assert report.comparisons_unresolved == 1
    assert report.analysis_warnings == ("nli_batch_failed",)
    assert report.conflicts and report.comparisons[0].method == "literal_fallback"


def test_provider_failure_cannot_yield_unqualified_sufficiency():
    class NLI:
        def classify(self, pairs):
            raise RuntimeError("provider unavailable")

    chunks = (item("a", "Employees receive 10 days.").chunk,
              item("b", "Employees receive 10 days.").chunk)
    cfg = replace(ComponentDConfig(), nli_failure_mode="incomplete", require_registered_sources=False)
    result = assess(EvidenceInput(request_id="r", original_query="employees", candidates=chunks), cfg,
                    nli=NLI(), support_verifier=lambda a, c: SupportJudgment(
                        status="supported", confidence=1, quote=c.text))
    assert result.processing_status is ProcessingStatus.OK
    assert result.evidence_status is not EvidenceStatus.SUFFICIENT
    assert "conflict_comparisons_unresolved" in result.decision_details["incomplete_reasons"]
    assert result.decision_details["conflict_analysis"]["comparisons_unresolved"] == 1


def test_uncertain_nli_abstains_and_entailment_is_not_conflict():
    class NLI:
        def classify(self, pairs):
            return [RelationScores(entailment=0.4, contradiction=0.3, neutral=0.3) for _ in pairs]

    report = analyze_evidence([item("a", "Employees may travel."),
                               item("b", "Employees can travel.")], nli=NLI())
    assert report.comparisons[0].relation == "insufficient"
    assert report.comparisons_unresolved == 1 and not report.conflicts


def test_mandatory_gap_is_separate_from_contradiction():
    chunks = (item("a", "Employees receive 10 days.").chunk,)
    result = assess(EvidenceInput(request_id="r", original_query="employees", candidates=chunks),
                    replace(ComponentDConfig(), require_registered_sources=False))
    gaps = result.decision_details["evidence_gaps"]
    assert any(g["reason"] == "mandatory_requirement_unanswered" and g["requirement_id"] for g in gaps)
    assert not result.conflicts


def test_numeric_units_and_parent_version_identity_are_preserved():
    parent = item("parent", "Employees receive 90 minutes.", "v2")
    child = item("child", "Employees receive 1 hour.", "v2", parent_id="parent")
    report = analyze_evidence([parent, child])
    conflict, = report.conflicts
    assert conflict.classification == "numerical"
    assert (conflict.left_version, conflict.right_version) == ("v2", "v2")
    assert numeric_conflict("Employees receive 1 hour.", "Employees receive 60 minutes.") == 0


def test_nli_batch_size_budget_and_determinism():
    class NLI:
        def __init__(self):
            self.calls = []

        def classify(self, pairs):
            self.calls.append(tuple(pairs))
            return [RelationScores(entailment=0.1, contradiction=0.8, neutral=0.1) for _ in pairs]

    candidates = [item(str(i), f"Employees receive {i} days.") for i in range(12)]
    cfg = replace(ComponentDConfig(), max_claim_comparisons=5, rerank_batch_size=2)
    nli = NLI()
    first = analyze_evidence(candidates, cfg, nli=nli)
    second = analyze_evidence(candidates, cfg, nli=NLI())
    assert first == second
    assert [len(call) for call in nli.calls] == [2, 2, 1]
    assert len(first.comparisons) == 5 and first.comparisons_skipped == 61
    zero = analyze_evidence(candidates, replace(cfg, max_claim_comparisons=0), nli=nli)
    assert zero.comparisons_skipped == 66 and len(nli.calls) == 3
