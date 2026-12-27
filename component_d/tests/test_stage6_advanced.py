from dataclasses import replace

import pytest

from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk, EvidenceInput, EvidenceStatus
from component_d.pipeline import assess
from component_d.stages.evidence_models import QueryAspect, RankedEvidence, SupportJudgment
from component_d.stages.stage4_authority import assess_authority
from component_d.stages.stage6_coverage import assess_coverage, plan_coverage


def evidence(n=3):
    return assess_authority([RankedEvidence(chunk=CandidateChunk(
        chunk_id=str(i), document_id=str(i), text=f"Employees receive {i + 10} days in 2024."),
        relevance=1, reranker_score=1, upstream_score=1) for i in range(n)])


def supported(a, c):
    return SupportJudgment(status="supported", confidence=1, quote=c.text)


def test_small_budget_covers_later_mandatory_before_optional():
    aspects = [QueryAspect(id="optional", text="examples", mandatory=False),
               QueryAspect(id="a", text="days"), QueryAspect(id="b", text="year")]
    result = assess_coverage(aspects, evidence(), verifier=supported,
                             config=replace(ComponentDConfig(), max_coverage_pairs=2))
    assert [c.requirement_id for c in result.matrix] == ["a", "b"]
    assert result.covered == ("a", "b")
    assert result.skipped_by_requirement == {"optional": 3, "a": 2, "b": 2}
    assert result.pairs_skipped == 7 and result.analysis_qualified


def test_zero_budget_reports_each_requirement():
    aspects = [QueryAspect(id=str(i), text="question") for i in range(3)]
    result = assess_coverage(aspects, evidence(2), config=replace(ComponentDConfig(), max_coverage_pairs=0))
    assert result.skipped_by_requirement == {"0": 2, "1": 2, "2": 2}
    assert result.missing == ("0", "1", "2") and not result.covered


def test_dependency_chain_requires_intermediate_support():
    aspects = [QueryAspect(id="a", text="first"), QueryAspect(id="b", text="second", dependencies=("a",)),
               QueryAspect(id="c", text="third", dependencies=("b",))]
    def verify(a, c):
        return supported(a, c) if a.id != "a" else SupportJudgment(status="unknown", confidence=0)
    result = assess_coverage(aspects, evidence(1), verifier=verify)
    assert not result.covered
    assert result.unresolved_dependencies == {"b": ("a",), "c": ("b",)}
    assert {c.status for c in result.matrix} == {"unknown", "dependency_unresolved"}


@pytest.mark.parametrize("deps", [(("missing",), ()), (("b",), ("a",))])
def test_invalid_dependencies_rejected(deps):
    with pytest.raises(ValueError, match="dependency|dependencies"):
        assess_coverage([QueryAspect(id="a", text="a", dependencies=deps[0]),
                         QueryAspect(id="b", text="b", dependencies=deps[1])], evidence())


def test_contradiction_blocks_support_and_preserves_quotes():
    def verify(a, c):
        return SupportJudgment(status="contradicted" if c.chunk_id == "1" else "supported",
                               confidence=1, quote=c.text)
    result = assess_coverage([QueryAspect(id="a", text="days")], evidence(2), verifier=verify)
    assert not result.covered and result.contradicted == ("a",)
    assert {c.status for c in result.matrix} == {"supported", "contradicted"}
    assert all(c.quote for c in result.matrix)


def test_explicit_constraints_are_checked_against_support_quote():
    aspects = plan_coverage("Which policy applies in 2025? How many days at least 12 days?")
    result = assess_coverage(aspects, evidence(1), verifier=supported)
    assert not result.covered
    assert result.partial == ("q1", "q2")
    assert all(a.original_query for a in aspects)


def test_multiple_chunks_and_requirements_keep_identity():
    aspects = [QueryAspect(id="a", text="days"), QueryAspect(id="b", text="year", dependencies=("a",))]
    result = assess_coverage(aspects, evidence(2), verifier=supported)
    assert result.covered == ("a", "b") and len(result.matrix) == 4
    assert {c.document_id for c in result.matrix} == {"0", "1"}
    assert result == assess_coverage(aspects, evidence(2), verifier=supported)


def test_pipeline_missing_dependency_prevents_sufficiency():
    chunk = evidence(1)[0].ranked.chunk
    aspects = [QueryAspect(id="a", text="first"), QueryAspect(id="b", text="second", dependencies=("a",))]
    result = assess(EvidenceInput(request_id="r", original_query="days", candidates=(chunk,)),
                    replace(ComponentDConfig(), require_registered_sources=False), query_requirements=aspects,
                    support_verifier=lambda a, c: supported(a, c) if a.id == "b"
                    else SupportJudgment(status="unknown", confidence=0))
    assert result.evidence_status is not EvidenceStatus.SUFFICIENT
    assert "coverage_dependencies_unresolved" in result.decision_details["incomplete_reasons"]
