from dataclasses import replace

import pytest

from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk, EvidenceInput, EvidenceStatus, ProcessingStatus
from component_d.pipeline import assess
from component_d.stages.stage1_validation import validate_candidates
from component_d.stages.evidence_models import SourceRecord, SupportJudgment
from component_d.stages.stage2_reranking import lexical_relevance, rerank
from component_d.stages.stage3_selection import select_evidence
from component_d.stages.stage4_authority import assess_authority
from component_d.stages.stage5_conflicts import detect_conflicts
from component_d.stages.stage6_coverage import assess_coverage, plan_coverage
from component_d.stages.stage7_context import count_tokens, pack_context


def chunk(id, text, **kwargs):
    return CandidateChunk(chunk_id=id, document_id=f"doc-{id}", text=text, **kwargs)


def request(*chunks, query="How many sick days?"):
    return EvidenceInput(request_id="r1", original_query=query, candidates=chunks)


def sick_days_support(aspect, candidate):
    if aspect.text == "sick days" and "sick days" in candidate.text:
        return SupportJudgment(status="supported", confidence=1, quote=candidate.text)
    return SupportJudgment(status="unsupported", confidence=1)


def test_complete_pipeline_returns_citations_and_sufficient_evidence():
    result = assess(request(chunk("a", "Employees have ten sick days each year."),
                            query="sick days"), support_verifier=sick_days_support,
                    source_registry={("doc-a", "unknown"): SourceRecord(
                        document_id="doc-a", document_version="unknown", authority_level="approved")})
    assert result.processing_status is ProcessingStatus.OK
    assert result.evidence_status is EvidenceStatus.SUFFICIENT
    assert result.citations[0].chunk_id == "a"
    assert "Employees have ten sick days" in result.packed_context
    assert result.coverage_summary["mandatory_ratio"] == 1


def test_empty_evidence_is_insufficient():
    result = assess(request(query="sick days"))
    assert result.processing_status is ProcessingStatus.OK
    assert result.evidence_status is EvidenceStatus.INSUFFICIENT
    assert result.missing_information == ("q1",)


def test_invalid_scorer_is_processing_error():
    result = assess(request(chunk("a", "sick days")), relevance_scorer=lambda *_: float("nan"))
    assert result.processing_status is ProcessingStatus.ERROR
    assert result.evidence_status is None
    assert result.error.stage == "reranking"


@pytest.mark.parametrize("query", ["", " " * 4, "a" * 2001])
def test_invalid_query_is_processing_error(query):
    assert assess(request(query=query)).processing_status is ProcessingStatus.ERROR


def test_ranking_selection_and_authority():
    validated = validate_candidates([
        chunk("a", "sick days", metadata={"authority_level": "draft"}),
        chunk("b", "sick days policy", provenance={"authority_level": "approved"}),
        chunk("c", "travel expense"),
    ])
    config = replace(ComponentDConfig(), selection_top_k=2)
    ranked = rerank("sick days", validated.accepted, config)
    assert ranked[0].chunk.chunk_id == "a"
    selected = select_evidence(ranked, config)
    assert len(selected) == 2
    authority = assess_authority(selected, config, registry={
        ("doc-b", "unknown"): SourceRecord(document_id="doc-b", document_version="unknown",
                                         authority_level="approved"),
    })
    assert authority[0].ranked.chunk.chunk_id == "b"


def test_conflict_prevents_unconditional_sufficiency():
    result = assess(request(chunk("a", "Employees receive 10 sick days."),
                            chunk("b", "Employees receive 12 sick days."),
                            query="sick days"), support_verifier=sick_days_support)
    assert len(result.conflicts) == 1
    assert result.evidence_status is EvidenceStatus.INSUFFICIENT


def test_coverage_and_context_budget():
    validated = validate_candidates([chunk("a", "sick days policy and other information")])
    evidence = assess_authority(rerank("sick days", validated.accepted))
    coverage = assess_coverage(plan_coverage("sick days; travel expenses"), evidence,
                               verifier=sick_days_support)
    assert coverage.covered == ("q1",)
    assert coverage.missing == ("q2",)
    assert coverage.mandatory_ratio == 0.5
    config = replace(ComponentDConfig(), max_context_tokens=12,
                     reserved_tokens_for_instructions=0, reserved_tokens_for_generation=0)
    packed = pack_context(evidence, config)
    assert count_tokens(packed.text) <= 12
    assert packed.items[0].citation.chunk_id == "a"


def test_conflict_scorer_validation():
    validated = validate_candidates([chunk("a", "one"), chunk("b", "two")])
    evidence = assess_authority(rerank("one two", validated.accepted))
    with pytest.raises(ValueError):
        detect_conflicts(evidence, scorer=lambda *_: 2)


def test_lexical_relevance_unicode():
    assert lexical_relevance("café", "Café policy") == 1


def test_optional_providers_are_required_when_enabled():
    config = replace(ComponentDConfig(), enable_parent_expansion=True)
    result = assess(request(chunk("a", "sick days")), config)
    assert result.processing_status is ProcessingStatus.ERROR
    assert result.error.stage == "selection"
    config = replace(ComponentDConfig(), enable_abstractive_compression=True)
    result = assess(request(chunk("a", "sick days")), config)
    assert result.processing_status is ProcessingStatus.ERROR
    assert result.error.stage == "context"


def test_parent_expansion_and_compression():
    validated = validate_candidates([chunk("child", "sick days", parent_id="parent")])
    ranked = rerank("sick days", validated.accepted)
    config = replace(ComponentDConfig(), enable_parent_expansion=True)
    parent = CandidateChunk(chunk_id="parent", document_id="doc-child", text="sick days policy")
    selected = select_evidence(ranked, config, parent_resolver=lambda _: parent,
                               parent_ranker=lambda p: rerank(
                                   "sick days", validate_candidates([p]).accepted)[0])
    assert [item.chunk.chunk_id for item in selected] == ["child", "parent"]
    config = replace(ComponentDConfig(), max_context_tokens=10,
                     reserved_tokens_for_instructions=0, reserved_tokens_for_generation=0,
                     enable_abstractive_compression=True)
    packed = pack_context(assess_authority(selected), config, compressor=lambda *_: "sick days")
    assert count_tokens(packed.text) <= 10


def test_coverage_reflects_packed_text():
    config = replace(ComponentDConfig(), max_context_tokens=9,
                     reserved_tokens_for_instructions=0, reserved_tokens_for_generation=0)
    result = assess(request(chunk("a", "sick days " + "extra " * 30 + "travel expenses"),
                            query="sick days; travel expenses"), config)
    assert "q2" in result.missing_information
