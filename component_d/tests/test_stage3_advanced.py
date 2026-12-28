from dataclasses import replace

import pytest

from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk, EvidenceInput, ProcessingStatus
from component_d.pipeline import assess
from component_d.stages.evidence_models import QueryAspect, RankedEvidence, SourceRecord, SupportJudgment
from component_d.stages.stage3_selection import reserve_authority_candidates, select_evidence_with_report


def ranked(cid, text, score=0.8, doc="d", version="v1", parent=None, source=None):
    chunk = CandidateChunk(chunk_id=cid, document_id=doc, document_version=version, text=text,
                           parent_id=parent, provenance={"source_id": source} if source else {})
    return RankedEvidence(chunk=chunk, relevance=score, reranker_score=score, upstream_score=score)


def cfg(**kw):
    return replace(ComponentDConfig(), **kw)


def ids(result):
    return [(e.chunk.document_id, e.chunk.document_version, e.chunk.chunk_id) for e in result.selected]


def test_coverage_diversity_and_distinct_versions():
    pool = [ranked("a", "sick days policy", .95), ranked("b", "sick days policy text", .94),
            ranked("c", "travel expenses", .75, doc="other", source="origin"),
            ranked("a", "sick days policy", .8, version="v2")]
    aspects = [QueryAspect(id="q1", text="sick days"), QueryAspect(id="q2", text="travel expenses")]
    result = select_evidence_with_report(pool, cfg(selection_top_k=3), aspects=aspects)
    assert ("other", "v1", "c") in ids(result)
    assert len(result.selected) == 3
    assert any(e.chunk.document_version == "v2" for e in result.selected)
    assert ids(result) == ids(select_evidence_with_report(pool[::-1], cfg(selection_top_k=3), aspects=aspects))


def test_duplicates_and_conflicting_identity():
    a = ranked("a", "policy")
    assert len(select_evidence_with_report([a, a]).selected) == 1
    with pytest.raises(ValueError, match="Conflicting records"):
        select_evidence_with_report([a, ranked("a", "different")])
    result = select_evidence_with_report([a, ranked("b", "policy")])
    assert len(result.selected) == 2


def test_parent_expansion_is_bounded_and_preserves_unselected_parents():
    child = ranked("c", "Employees receive sick days", .9, parent="p")
    parent = ranked("p", "Employees receive 12 sick days", .7)
    result = select_evidence_with_report([child], cfg(enable_parent_expansion=True, selection_top_k=1),
        parent_resolver=lambda _: parent.chunk, parent_ranker=lambda _: parent)
    assert [e.chunk.chunk_id for e in result.expanded] == ["p"]
    assert len(result.selected) == 1
    with pytest.raises(ValueError, match="Parent reference"):
        select_evidence_with_report([child], cfg(enable_parent_expansion=True),
            parent_resolver=lambda _: parent.chunk.model_copy(update={"document_version": "v2"}),
            parent_ranker=lambda _: parent)


def test_parent_cycles_and_duplicate_resolution():
    a = ranked("a", "policy a", .9, parent="p")
    b = ranked("b", "policy b", .85, parent="p")
    parent = ranked("p", "policy parent", .8, parent="a")
    calls = []
    result = select_evidence_with_report([a, b], cfg(enable_parent_expansion=True),
        parent_resolver=lambda c: calls.append(c.chunk_id) or parent.chunk, parent_ranker=lambda _: parent)
    assert calls == ["a"] and "selection:parent_cycle" in result.warnings and not result.expanded
    cycle = select_evidence_with_report([a, parent], cfg(enable_parent_expansion=True),
        parent_resolver=lambda _: None, parent_ranker=lambda _: parent)
    assert "selection:parent_cycle" in cycle.warnings


def test_zero_and_exhausted_budgets():
    pool = [ranked(str(i), f"policy {i}", parent="p") for i in range(5)]
    empty = select_evidence_with_report(pool, cfg(selection_candidate_budget=0))
    assert not empty.selected and "selection:candidate_budget_exhausted" in empty.warnings
    limited = select_evidence_with_report(pool, cfg(selection_candidate_budget=3,
        selection_max_similarity_comparisons=1, selection_max_parent_resolutions=0,
        enable_parent_expansion=True), parent_resolver=lambda _: None, parent_ranker=lambda _: pool[0])
    assert limited.similarity_comparisons == 1
    assert "selection:similarity_budget_exhausted" in limited.warnings
    assert "selection:parent_budget_exhausted" in limited.warnings


def test_soft_token_budget_protects_mandatory_and_conflict():
    pool = [ranked("a", "Employees receive 10 sick days.", .9),
            ranked("b", "Employees receive 12 sick days.", .8, doc="other")]
    result = select_evidence_with_report(pool, token_budget=12,
                                         aspects=[QueryAspect(id="q", text="sick days")])
    assert len(result.selected) == 2
    assert "selection:estimated_token_overflow" in result.warnings
    assert not select_evidence_with_report(pool, token_budget=0).selected
    long = ranked("long", "travel expenses " + "details " * 50, .7, doc="travel")
    result = select_evidence_with_report([pool[0], long], token_budget=12,
        aspects=[QueryAspect(id="q1", text="sick days"), QueryAspect(id="q2", text="travel expenses")])
    assert any(e.chunk.chunk_id == "long" for e in result.selected)


def test_adaptive_stop_requires_coverage_hints():
    pool = [ranked(str(i), "sick days", .3, doc="d") for i in range(5)]
    config = cfg(selection_min_k=2, selection_min_marginal_gain=1)
    stopped = select_evidence_with_report(pool, config, aspects=[QueryAspect(id="q", text="sick days")])
    assert len(stopped.selected) == 2 and "selection:adaptive_stop" in stopped.warnings
    missing = select_evidence_with_report(pool, config, aspects=[QueryAspect(id="q", text="travel expenses")])
    assert len(missing.selected) == 5


def test_registry_authority_is_bounded_and_cannot_override_relevance_floor():
    draft = ranked("a", "policy", .8, doc="draft")
    approved = ranked("b", "policy", .7, doc="approved")
    registry = {(d, "v1"): SourceRecord(document_id=d, document_version="v1", authority_level=level)
                for d, level in (("draft", "draft"), ("approved", "approved"))}
    result = select_evidence_with_report([draft, approved], cfg(selection_top_k=1,
        selection_authority_weight=.2), source_registry=registry)
    assert ids(result)[0][0] == "approved"
    low = ranked("c", "policy", .1, doc="approved")
    assert ids(select_evidence_with_report([draft, low], source_registry=registry))[0][0] == "draft"


def test_registry_rescue_after_stage2_adaptive_pruning_reaches_stage5():
    draft = ranked("a", "Employees receive 10 days.", .9, doc="draft")
    approved = ranked("b", "Employees receive 12 days.", .7, doc="approved")
    registry = {(d, "v1"): SourceRecord(document_id=d, document_version="v1", authority_level=level)
                for d, level in (("draft", "draft"), ("approved", "approved"))}
    config = cfg(min_rerank_k=1, rerank_score_gap=.1, score_fusion_alpha=1,
                 selection_top_k=1, selection_authority_weight=.2)
    result = assess(EvidenceInput(request_id="r", original_query="days", candidates=(draft.chunk, approved.chunk)),
        config, source_registry=registry, relevance_scorer=lambda q, t: .9 if "10" in t else .7,
        support_verifier=lambda a, c: SupportJudgment(status="supported", confidence=1, quote=c.text))
    assert result.processing_status is ProcessingStatus.OK
    assert result.citations[0].document_id == "approved"
    assert len(result.conflicts) == 1
    assert "material_conflict" in result.decision_details["hard_gate_failures"]


def test_low_scoring_expanded_parent_still_reaches_conflict_analysis():
    child = ranked("c", "Employees receive 10 days.", .9, parent="p").chunk
    parent = ranked("p", "Employees receive 12 days.", .1).chunk
    result = assess(EvidenceInput(request_id="r", original_query="days", candidates=(child,)),
        cfg(enable_parent_expansion=True, score_fusion_alpha=1, require_registered_sources=False),
        parent_resolver=lambda _: parent, relevance_scorer=lambda q, text: .1 if "12" in text else .9)
    assert result.processing_status is ProcessingStatus.OK
    assert any({c["left_id"], c["right_id"]} == {"c", "p"} for c in result.conflicts)
    assert result.decision_details["selection_metrics"]["expanded_parents"] == 1


def test_reserve_does_not_use_unregistered_declarations():
    a, b = ranked("a", "a", .9), ranked("b", "b", .7, doc="other")
    assert reserve_authority_candidates([a], [a, b], {}, {"approved": 1}, cfg()) == (a,)


def test_origin_diversity_is_distinct_from_document_diversity():
    pool = [ranked("a", "policy", .9, doc="a", source="origin1"),
            ranked("b", "policy", .85, doc="b", source="origin1"),
            ranked("c", "policy", .85, doc="c", source="origin2")]
    result = select_evidence_with_report(pool, cfg(selection_top_k=2))
    assert [e.chunk.chunk_id for e in result.selected] == ["a", "c"]
