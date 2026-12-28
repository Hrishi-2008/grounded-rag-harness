from dataclasses import replace

import pytest

from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk, EvidenceInput, EvidenceStatus
from component_d.pipeline import assess
from component_d.stages.evidence_models import QueryAspect, RankedEvidence, RelationScores, SupportJudgment
from component_d.stages.stage4_authority import assess_authority
from component_d.stages.stage6_coverage import NLISupportVerifier, assess_coverage, plan_coverage


def evidence(text="Employees receive 10 sick days."):
    chunk = CandidateChunk(chunk_id="c", document_id="d", text=text)
    return assess_authority([RankedEvidence(chunk=chunk, relevance=1, reranker_score=1, upstream_score=1)])


def test_plan_distinguishes_intent_and_optional_requirements():
    aspects = plan_coverage('How many days does "Acme" provide? optional: policy examples')
    assert aspects[0].intent == "quantity"
    assert aspects[0].entities == ("Acme",)
    assert aspects[0].mandatory
    assert not aspects[1].mandatory


def test_mention_without_verifier_cannot_prove_support():
    result = assess_coverage(plan_coverage("How many sick days?"), evidence("This discusses sick days."))
    assert result.mandatory_ratio == 0
    assert result.matrix[0].status == "unknown"
    request = EvidenceInput(request_id="r", original_query="How many sick days?",
                            candidates=(evidence("This discusses sick days.")[0].ranked.chunk,))
    assert assess(request).evidence_status is not EvidenceStatus.SUFFICIENT


def test_weighted_partial_and_quote_validation():
    aspects = [QueryAspect(id="a", text="days", weight=2),
               QueryAspect(id="b", text="eligibility", mandatory=False)]

    def verify(aspect, chunk):
        if aspect.id == "a":
            return SupportJudgment(status="supported", confidence=0.9, quote="10 sick days")
        return SupportJudgment(status="partial", confidence=0.6, quote="Employees")

    result = assess_coverage(aspects, evidence(), verifier=verify)
    assert result.mandatory_ratio == 1
    assert result.weighted_ratio == pytest.approx(2.5 / 3)
    assert result.partial == ("b",)
    with pytest.raises(ValueError, match="quote"):
        assess_coverage(aspects, evidence(), verifier=lambda *_: SupportJudgment(
            status="supported", confidence=1, quote="invented"))


def test_nli_hypothesis_adapter_and_unavailable_hypothesis():
    class FakeNLI:
        def classify(self, pairs):
            return [RelationScores(entailment=0.95, contradiction=0.02, neutral=0.03) for _ in pairs]

    verifier = NLISupportVerifier(FakeNLI(), lambda a: "The policy specifies sick days." if a.id == "a" else None)
    aspects = [QueryAspect(id="a", text="sick days"), QueryAspect(id="b", text="travel")]
    result = assess_coverage(aspects, evidence(), verifier=verifier)
    assert result.covered == ("a",)
    assert result.missing == ("b",)


def test_coverage_budget_and_duplicate_ids():
    aspects = plan_coverage("sick days; travel")
    result = assess_coverage(aspects, evidence(), config=replace(ComponentDConfig(), max_coverage_pairs=0))
    assert result.pairs_skipped == 2
    assert result.mandatory_ratio == 0
    with pytest.raises(ValueError, match="unique"):
        assess_coverage([aspects[0], aspects[0]], evidence())


def test_pipeline_accepts_explicit_weighted_requirements():
    chunk = evidence()[0].ranked.chunk
    request = EvidenceInput(request_id="r", original_query="sick days", candidates=(chunk,))
    aspects = [QueryAspect(id="quantity", text="number of days", weight=2),
               QueryAspect(id="exceptions", text="exceptions", mandatory=False)]
    result = assess(request, query_requirements=aspects,
                    support_verifier=lambda a, c: SupportJudgment(
                        status="supported" if a.id == "quantity" else "unsupported",
                        confidence=1, quote="10 sick days" if a.id == "quantity" else ""))
    assert result.coverage_summary["covered"] == ("quantity",)
    assert result.coverage_summary["missing"] == ("exceptions",)
