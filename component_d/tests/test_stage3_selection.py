from dataclasses import replace

import pytest

from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk
from component_d.stages.evidence_models import QueryAspect, RankedEvidence
from component_d.stages.stage3_selection import select_evidence


def ranked(id, doc, text, score, **kwargs):
    chunk = CandidateChunk(chunk_id=id, document_id=doc, text=text, **kwargs)
    return RankedEvidence(chunk=chunk, relevance=score, reranker_score=score, upstream_score=score)


def test_coverage_and_source_diversity_are_preferences():
    pool = [ranked("a", "d1", "sick days", 0.95),
            ranked("b", "d1", "sick days policy", 0.9),
            ranked("c", "d2", "travel expenses", 0.8)]
    config = replace(ComponentDConfig(), selection_top_k=2)
    aspects = [QueryAspect(id="q1", text="sick days"), QueryAspect(id="q2", text="travel expenses")]
    result = select_evidence(pool, config, aspects=aspects)
    assert {r.chunk.chunk_id for r in result} == {"a", "c"}
    assert all(r.selection_reason for r in result)


def test_threshold_and_duplicate_identity():
    a = ranked("a", "d", "policy", 0.9)
    b = ranked("b", "d", "other", 0.1)
    assert len(select_evidence([a, a, b])) == 1
    different = ranked("a", "d", "different policy", 0.9)
    with pytest.raises(ValueError, match="Conflicting records"):
        select_evidence([a, different])


def test_parent_is_independently_scored_and_top_k_is_enforced():
    child = ranked("c", "d", "child", 0.8, parent_id="p")
    parent = ranked("p", "d", "parent", 0.95)
    config = replace(ComponentDConfig(), enable_parent_expansion=True, selection_top_k=1)
    result = select_evidence([child], config, parent_resolver=lambda _: parent.chunk,
                             parent_ranker=lambda _: parent)
    assert len(result) == 1
    assert result[0].chunk.chunk_id == "p"
    assert result[0].relevance == 0.95


def test_mismatched_parent_reference_is_rejected():
    child = ranked("c", "d", "child", 0.8, parent_id="p")
    parent = ranked("p", "other", "parent", 0.9)
    config = replace(ComponentDConfig(), enable_parent_expansion=True)
    with pytest.raises(ValueError, match="Parent reference"):
        select_evidence([child], config, parent_resolver=lambda _: parent.chunk,
                        parent_ranker=lambda _: parent)
