from dataclasses import replace
from datetime import date

from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk, EvidenceInput, EvidenceStatus, ProcessingStatus
from component_d.pipeline import assess
from component_d.stages.evidence_models import RankedEvidence, SourceRecord, SupportJudgment
from component_d.stages.stage5_conflicts import analyze_evidence
from component_d.tests.benchmark_stage5_ordering import benchmark, pool


def ranked(doc, text, version="v1", chunk_id=None):
    chunk = CandidateChunk(chunk_id=chunk_id or f"{doc}-{version}", document_id=doc,
                           document_version=version, text=text)
    return RankedEvidence(chunk=chunk, relevance=1, reranker_score=1, upstream_score=1)


def config(limit):
    return replace(ComponentDConfig(), max_claim_comparisons=limit)


def test_later_documents_recover_labeled_conflicts_with_small_budget():
    rows = benchmark((1, 3, 6))
    assert rows == [(1, 0, 1, 6, 1), (3, 0, 3, 6, 3), (6, 0, 6, 6, 6)]
    report = analyze_evidence(pool(), config(6))
    assert {c.right_document_id for c in report.conflicts} == {f"later{i}" for i in range(6)}
    assert report.comparisons_skipped > 0


def test_subjects_are_balanced_and_do_not_create_conflicts():
    candidates = [ranked("a", "Employees receive 10 days. " * 10 + "Contractors receive 3 days."),
                  ranked("b", "Employees receive 12 days."),
                  ranked("c", "Contractors receive 5 days."),
                  ranked("d", "Visitors receive 7 days.")]
    report = analyze_evidence(candidates, config(2))
    assert {c.subject for c in report.conflicts} == {"employees", "contractors"}
    assert len(report.comparisons) == 2


def test_same_document_versions_are_compared_and_preserved():
    report = analyze_evidence([ranked("policy", "Employees receive 10 days.", "v1"),
                               ranked("policy", "Employees receive 12 days.", "v2"),
                               ranked("policy", "Other details apply.", "v1", "extra")], config(1))
    conflict = report.conflicts[0]
    assert (conflict.left_version, conflict.right_version) == ("v1", "v2")
    assert conflict.temporal_status == "version_uncertain"
    assert conflict.material


def test_known_disjoint_period_is_deferred_but_not_deleted():
    candidates = [ranked("old", "Employees receive 8 days."),
                  ranked("current", "Employees receive 10 days."),
                  ranked("other", "Employees receive 12 days.")]
    registry = {("old", "v1"): SourceRecord(document_id="old", document_version="v1",
                   authority_level="approved", expires_on=date(2020, 12, 31)),
                ("current", "v1"): SourceRecord(document_id="current", document_version="v1",
                   authority_level="approved", effective_from=date(2021, 1, 1)),
                ("other", "v1"): SourceRecord(document_id="other", document_version="v1",
                   authority_level="approved", effective_from=date(2021, 1, 1))}
    report = analyze_evidence(candidates, config(1), registry=registry)
    assert len(report.conflicts) == 1
    assert {report.conflicts[0].left_document_id, report.conflicts[0].right_document_id} == {"current", "other"}
    assert report.conflicts[0].material
    full = analyze_evidence(candidates, config(3), registry=registry)
    assert any(c.temporal_status == "different_periods" and not c.material for c in full.conflicts)


def test_zero_budget_and_single_claim_report_exact_skips():
    report = analyze_evidence(pool(), config(0))
    n = len(report.claims)
    assert not report.comparisons and not report.conflicts
    assert report.comparisons_skipped == n * (n - 1) // 2
    assert analyze_evidence([ranked("a", "Employees receive 1 day.")], config(0)).comparisons_skipped == 0


def test_large_pool_budget_determinism_and_complete_provenance():
    candidates = [ranked(f"doc{i}", f"Group{i} receives 10 days.") for i in range(1200)]
    candidates += [ranked("late", "Group1199 receives 12 days.")]
    first = analyze_evidence(candidates, config(3))
    second = analyze_evidence(candidates, config(3))
    assert first.comparisons == second.comparisons
    assert len(first.comparisons) == 3
    assert len(first.conflicts) == 1
    assert {first.conflicts[0].left_document_id, first.conflicts[0].right_document_id} == {"doc1199", "late"}
    assert len(first.claims) == 1201
    assert first.comparisons_skipped == 1201 * 1200 // 2 - 3
    assert len({(c.left.document_id, c.left.index, c.right.document_id, c.right.index)
                for c in first.comparisons}) == 3


def test_cross_document_priority_without_numeric_template():
    candidates = [ranked("a", "Other receives help. " * 12 + "Employees are eligible."),
                  ranked("b", "Employees are ineligible.")]
    def scorer(a, b):
        return 0.9 if {a, b} == {"Employees are eligible.", "Employees are ineligible."} else 0

    report = analyze_evidence(candidates, config(1), scorer=scorer)
    assert len(report.conflicts) == 1
    assert report.conflicts[0].confidence == 0.9
    assert report.comparisons_skipped > 0


def test_incomplete_analysis_still_prevents_full_sufficiency():
    chunks = (ranked("a", "Employees receive 10 days. Contractors receive help.").chunk,
              ranked("b", "Visitors receive help.").chunk)
    cfg = replace(config(1), require_registered_sources=False)
    result = assess(EvidenceInput(request_id="r", original_query="employees", candidates=chunks), cfg,
                    support_verifier=lambda a, c: SupportJudgment(
                        status="supported", confidence=1, quote=c.text))
    assert result.processing_status is ProcessingStatus.OK
    assert result.decision_details["analysis_incomplete"] is True
    assert result.evidence_status is not EvidenceStatus.SUFFICIENT
    assert "conflicts:comparisons_skipped:2" in result.warnings


def test_provider_calls_respect_budget_and_original_orientation():
    candidates = [ranked("a", "Employees receive 10 days. Employees receive 11 days."),
                  ranked("b", "Employees receive 12 days."),
                  ranked("c", "Employees receive 13 days.")]
    calls = []

    def scorer(a, b):
        calls.append((a, b))
        return 0.5

    result = analyze_evidence(candidates, config(2), scorer=scorer)
    assert len(calls) == len(result.comparisons) == 2
    assert result.comparisons_skipped == 4
    assert not result.conflicts  # Existing confidence threshold remains authoritative.
    assert all((a, b) == (c.left.text, c.right.text)
               for (a, b), c in zip(calls, result.comparisons, strict=True))
