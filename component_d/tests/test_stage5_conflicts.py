from datetime import date
from dataclasses import replace

import pytest

from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk, EvidenceInput
from component_d.pipeline import assess
from component_d.stages.evidence_models import RankedEvidence, RelationScores, SourceRecord
from component_d.stages.stage5_conflicts import analyze_evidence


def ranked(text, id, doc="d", version="v1"):
    chunk = CandidateChunk(chunk_id=id, document_id=doc, document_version=version, text=text)
    return RankedEvidence(chunk=chunk, relevance=0.8, reranker_score=0.8, upstream_score=1)


def test_claims_numeric_conflicts_and_unrelated_subjects():
    report = analyze_evidence([ranked("Employees receive 10 sick days.", "a"),
                               ranked("Employees receive 12 sick days.", "b", "d2"),
                               ranked("Contractors receive 15 sick days.", "c", "d3")])
    assert len(report.claims) == 3
    assert len(report.conflicts) == 1
    assert report.conflicts[0].left_id == "a"
    assert all(c.relation == "neutral" for c in report.comparisons if c.right.chunk_id == "c")


def test_temporal_qualification_and_comparison_limit():
    pool = [ranked("Employees receive 10 days.", "a", version="v1"),
            ranked("Employees receive 12 days.", "b", version="v2")]
    registry = {
        ("d", "v1"): SourceRecord(document_id="d", document_version="v1", authority_level="approved",
                                 expires_on=date(2023, 12, 31)),
        ("d", "v2"): SourceRecord(document_id="d", document_version="v2", authority_level="approved",
                                 effective_from=date(2024, 1, 1)),
    }
    report = analyze_evidence(pool, registry=registry)
    assert report.conflicts[0].temporal_status == "different_periods"
    assert not report.conflicts[0].material
    limited = analyze_evidence(pool, replace(ComponentDConfig(), max_claim_comparisons=0))
    assert limited.comparisons_skipped == 1
    assert not limited.comparisons


def test_nli_batch_and_entity_resolution():
    class FakeNLI:
        def classify(self, pairs):
            return [RelationScores(entailment=0.1, contradiction=0.8, neutral=0.1) for _ in pairs]

    report = analyze_evidence([ranked("Staff receive 10 days.", "a"),
                               ranked("Employees receive 12 days.", "b", "d2")],
                              nli=FakeNLI(), entity_resolver=lambda s: "employees" if s == "staff" else s)
    assert len(report.conflicts) == 1
    assert report.comparisons[0].relation == "contradiction"


def test_invalid_nli_result_fails():
    class BrokenNLI:
        def classify(self, pairs):
            return []

    with pytest.raises(ValueError, match="incorrect number"):
        analyze_evidence([ranked("Staff receive 10 days.", "a"),
                          ranked("Staff receive 12 days.", "b", "d2")], nli=BrokenNLI())


def test_pipeline_checks_broader_pool_than_selection():
    a = ranked("Employees receive 10 sick days.", "a", "d1")
    b = ranked("Employees receive 12 sick days.", "b", "d2")
    request = EvidenceInput(request_id="r", original_query="sick days", candidates=(a.chunk, b.chunk))
    result = assess(request, replace(ComponentDConfig(), selection_top_k=1))
    assert len(result.conflicts) == 1


def test_single_source_gap_is_reported_without_inventing_a_conflict():
    report = analyze_evidence([ranked("Employees receive 10 days.", "a")])
    assert not report.conflicts
    assert report.gaps[0].reason == "independent_support_not_observed"
