from dataclasses import replace

import pytest

from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk, EvidenceInput, EvidenceStatus, ProcessingStatus
from component_d.evaluate_semantics import coverage_metrics, fixture_support, old_plan, ranking_metrics, relation_metrics
from component_d.pipeline import assess
from component_d.semantic_eval_data import ALIASES
from component_d.stages.evidence_models import QueryAspect, RankedEvidence, RelationScores, SupportJudgment
from component_d.stages.stage2_reranking import GlossaryReranker, lexical_relevance
from component_d.stages.stage5_conflicts import analyze_evidence, literal_conflict, numeric_conflict
from component_d.stages.stage6_coverage import LocalQASupportVerifier, assess_coverage, plan_coverage
from component_d.stages.stage4_authority import assess_authority


def item(doc, text):
    return RankedEvidence(chunk=CandidateChunk(chunk_id=doc, document_id=doc, text=text),
                          relevance=1, reranker_score=1, upstream_score=1)


def test_glossary_improves_paraphrase_but_does_not_prove_support():
    query = "car repair costs"
    passages = ["Car repair policy is reviewed annually.", "Automobile servicing costs $80."]
    assert lexical_relevance(query, passages[0]) > lexical_relevance(query, passages[1])
    scores = GlossaryReranker(ALIASES).score_batch(query, passages)
    assert scores[1] > scores[0]
    with pytest.raises(ValueError, match="multiple meanings"):
        GlossaryReranker({"car": ["vehicle"], "truck": ["vehicle"]})


def test_literal_negation_is_narrow_and_numeric_still_works():
    assert literal_conflict("Employees are eligible.", "Employees are not eligible.") == 0.8
    assert literal_conflict("Employees are not only eligible.", "Employees are eligible.") == 0
    assert literal_conflict("Employees receive 10 days.", "Employees receive 12 days.") == 0.8
    report = analyze_evidence([item("a", "Employees are eligible."), item("b", "Employees are not eligible.")])
    assert len(report.conflicts) == 1
    assert report.conflicts[0].confidence == 0.8


def test_explicit_coordinated_questions_keep_mandatory_requirements():
    aspects = plan_coverage("How many sick days do employees receive and how many vacation days do employees receive?")
    assert len(aspects) == 2 and all(a.mandatory for a in aspects)
    request = EvidenceInput(request_id="r", original_query=(
        "How many sick days do employees receive and how many vacation days do employees receive?"),
        candidates=(item("a", "Employees receive 10 sick days.").chunk,))
    result = assess(request, replace(ComponentDConfig(), require_registered_sources=False),
                    support_verifier=fixture_support)
    assert result.processing_status is ProcessingStatus.OK
    assert result.evidence_status is EvidenceStatus.INSUFFICIENT
    assert result.missing_information == ("q2",)


def test_ambiguous_coordination_cannot_be_marked_fully_covered():
    aspects = plan_coverage("How many sick days do employees and contractors receive?")
    assert aspects[0].requires_decomposition
    result = assess_coverage(aspects, assess_authority([item("a", "Employees receive 10 sick days.")]),
                           verifier=lambda a, c: SupportJudgment(status="supported", confidence=1, quote=c.text))
    assert not result.covered and result.partial == ("q1",)


def test_qa_adapter_validates_spans_and_abstains():
    verifier = LocalQASupportVerifier.__new__(LocalQASupportVerifier)
    verifier.threshold = 0.8
    verifier.qa = lambda **_: {"score": 0.9, "start": 18, "end": 20, "answer": "10"}
    chunk = item("a", "Employees receive 10 days.").chunk
    aspect = QueryAspect(id="q", text="How many days?")
    assert verifier.assess_batch([(aspect, chunk)])[0].quote == "10"
    verifier.qa = lambda **_: {"score": 0.4, "start": 0, "end": 0, "answer": ""}
    assert verifier.assess_batch([(aspect, chunk)])[0].status == "unknown"
    verifier.qa = lambda **_: {"score": 0.9, "start": 0, "end": 2, "answer": "invented"}
    assert verifier.assess_batch([(aspect, chunk)])[0].status == "unknown"
    verifier.qa = lambda **_: {"score": 0.9, "start": -1, "end": 2, "answer": "x"}
    with pytest.raises(ValueError, match="Invalid QA"):
        verifier.assess_batch([(aspect, chunk)])


def test_evaluation_metrics_are_reproducible():
    base = ranking_metrics(lambda q, ps: [lexical_relevance(q, p) for p in ps])
    improved = ranking_metrics(GlossaryReranker(ALIASES).score_batch)
    assert improved["MRR"] > base["MRR"]
    assert relation_metrics(literal_conflict)["contradiction_recall"] > relation_metrics(numeric_conflict)["contradiction_recall"]
    assert coverage_metrics(plan_coverage, fixture_support)["requirement_recall"] > coverage_metrics(
        old_plan, fixture_support)["requirement_recall"]


def test_unmatched_subject_nli_is_explicit_and_keeps_provenance():
    class FakeNLI:
        def classify(self, pairs):
            return [RelationScores(entailment=0.05, contradiction=0.9, neutral=0.05) for _ in pairs]

    candidates = [item("a", "Employees may work remotely."),
                  item("b", "Staff members may not work remotely.")]
    assert not analyze_evidence(candidates, nli=FakeNLI()).conflicts
    report = analyze_evidence(candidates, nli=FakeNLI(), nli_compare_unmatched_subjects=True)
    assert len(report.conflicts) == 1
    assert report.conflicts[0].subject == "unresolved"
    assert report.conflicts[0].confidence == 0.9
    assert (report.conflicts[0].left_document_id, report.conflicts[0].right_document_id) == ("a", "b")
