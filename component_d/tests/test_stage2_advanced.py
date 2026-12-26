from dataclasses import replace
from types import SimpleNamespace

import pytest

from component_d.config import ComponentDConfig
from component_d.contracts import EvidenceInput, EvidenceStatus, ProcessingStatus
from component_d.optimization import OptimizationRuntime, TransientProviderError
from component_d.pipeline import assess
from component_d.stages.stage1_validation import validate_candidates
from component_d.stages.stage2_reranking import (BiEncoderReranker, CrossEncoderReranker,
                                                query_features, rerank)


def candidates(rows):
    return validate_candidates([dict(chunk_id=cid, document_id=doc, document_version=version,
        text=text, parent_id=parent, **signals) for cid, doc, version, text, parent, signals in rows],
        ComponentDConfig(max_similarity_pairs=0)).accepted


def row(cid, text, doc="d", version="v1", parent=None, **signals):
    return cid, doc, version, text, parent, signals


def test_biencoder_cosine_cache_reuse_and_dimensions():
    calls = []
    def encode(texts):
        calls.append(tuple(texts))
        return [[1, 0] if t in ("query", "relevant") else [0, 1] for t in texts]
    scorer = BiEncoderReranker(encode, batch_size=2, cache_entries=8)
    assert scorer.score_batch("query", ["relevant", "other", "relevant"]) == [1, 0.5, 1]
    assert scorer.score_batch("query", ["other"]) == [0.5]
    assert calls == [("query", "relevant"), ("other",)]
    result = rerank("query", candidates([row("a", "other"), row("b", "relevant")]),
                    replace(ComponentDConfig(), score_fusion_alpha=1), scorer=scorer)
    assert result[0].chunk.chunk_id == "b" and result[0].scoring_method == "bi_encoder"
    bad = BiEncoderReranker(lambda texts: [[1] if t == "q" else [1, 2] for t in texts])
    with pytest.raises(ValueError, match="dimensions"):
        bad.score_batch("q", ["p"])


@pytest.mark.parametrize("vector", [[0, 0], [float("nan")], [float("inf")], [True], []])
def test_invalid_embeddings_fail(vector):
    with pytest.raises(ValueError):
        BiEncoderReranker(lambda texts: [vector for _ in texts]).score_batch("q", ["p"])


def test_cross_encoder_batch_contract_and_sigmoid():
    calls = []
    scorer = CrossEncoderReranker.__new__(CrossEncoderReranker)
    scorer.batch_size, scorer.activation = 2, object()
    scorer.model = SimpleNamespace(predict=lambda pairs, **kw: calls.append((pairs, kw)) or [-1000, 0, 1000])
    assert scorer.score_batch("q", ["a", "b", "c"]) == [0, 0.5, 1]
    assert calls[0][1]["batch_size"] == 2
    scorer.model = SimpleNamespace(predict=lambda *a, **kw: [float("nan")])
    with pytest.raises(ValueError, match="non-finite"):
        scorer.score_batch("q", ["a"])


def test_rrf_missing_ties_and_scale_invariance():
    cfg = replace(ComponentDConfig(), upstream_fusion="rrf", vector_signal_weight=1,
                  keyword_signal_weight=1, score_fusion_alpha=0, rerank_evidence_reserve=0)
    def run(scale):
        rows = [row("a", "a", vector_score=0.8, keyword_score=10 * scale),
                row("b", "b", vector_score=0.8, keyword_score=5 * scale),
                row("c", "c", vector_score=None, keyword_score=None)]
        return rerank("q", candidates(rows), cfg)
    first, second = run(1), run(1000)
    assert [(e.chunk.chunk_id, e.relevance) for e in first] == [(e.chunk.chunk_id, e.relevance) for e in second]
    assert first[0].relevance == 1 and 0 < first[1].relevance < 1 and first[2].relevance == 0


def test_ties_and_missing_rank_are_deterministic():
    rows = [row("z", "same"), row("a", "same"), row("b", "same")]
    cfg = replace(ComponentDConfig(), score_fusion_alpha=1)
    def order(data):
        return [x.chunk.chunk_id for x in rerank("q", candidates(data), cfg, scorer=lambda *_: 0.5)]
    assert order(rows) == order(list(reversed(rows))) == ["a", "b", "z"]
    assert all(x.upstream_score == 0 for x in rerank("q", candidates(rows), cfg))


def test_duplicate_passage_scores_reused_but_versions_preserved():
    calls = []
    class Scorer:
        def score_batch(self, q, ps):
            calls.extend(ps)
            return [0.8] * len(ps)
    rows = [row("a", "same"), row("a", "same", version="v2"), row("b", "other")]
    result = rerank("q", candidates(rows), scorer=Scorer())
    assert calls == ["same", "other"]
    assert len(result) == 3 and {e.chunk.document_version for e in result} == {"v1", "v2"}


def test_query_cues_reserve_temporal_evidence_without_score_boost():
    rows = [row(str(i), f"policy text {i}") for i in range(4)] + [row("z", "Policy effective 2025")]
    cfg = replace(ComponentDConfig(), rerank_pool_size=4, score_fusion_alpha=1, rerank_evidence_reserve=1)
    score = lambda q, t: 0.7 if "2025" in t else 0.9
    temporal = rerank("When is the current policy?", candidates(rows), cfg, scorer=score)
    generic = rerank("policy", candidates(rows), cfg, scorer=score)
    assert "temporal" in query_features("When is the current policy?")
    assert "z" in {x.chunk.chunk_id for x in temporal}
    assert "z" not in {x.chunk.chunk_id for x in generic}
    assert next(x for x in temporal if x.chunk.chunk_id == "z").relevance == 0.7


def test_reserve_preserves_cross_document_conflict_for_stage5():
    rows = [row(str(i), f"Employees receive 10 sick days. Note {i}.") for i in range(4)]
    rows.append(row("z", "Employees receive 12 sick days.", doc="other"))
    validated = candidates(rows)
    cfg = replace(ComponentDConfig(), rerank_pool_size=4, rerank_evidence_reserve=1,
                  score_fusion_alpha=1, require_registered_sources=False, adaptive_top_k=False)
    scorer = lambda q, t: 0.6 if "12 sick" in t else 0.95
    result = assess(EvidenceInput(request_id="r", original_query="sick days", candidates=tuple(x.chunk for x in validated)),
                    cfg, relevance_scorer=scorer)
    assert result.processing_status is ProcessingStatus.OK
    assert any("z" in (c["left_id"], c["right_id"]) for c in result.conflicts)
    assert result.evidence_status is EvidenceStatus.INSUFFICIENT
    assert result.decision_details["analysis_incomplete"] is True


@pytest.mark.parametrize("linked", [False, True])
def test_reserve_retains_version_or_parent(linked):
    rows = [row(str(i), f"policy {i}", parent="p" if linked and i == 0 else None) for i in range(4)]
    rows.append(row("p", "important policy", version="v1" if linked else "v2"))
    cfg = replace(ComponentDConfig(), rerank_pool_size=4, rerank_evidence_reserve=1, score_fusion_alpha=1,
                  adaptive_top_k=False)
    result = rerank("policy", candidates(rows), cfg, scorer=lambda q, t: 0.6 if "important" in t else 0.9)
    assert any(x.chunk.chunk_id == "p" for x in result)


def test_weighted_keyword_normalization_handles_extreme_finite_values():
    cfg = replace(ComponentDConfig(), rank_signal_weight=0, keyword_signal_weight=1, score_fusion_alpha=0)
    result = rerank("q", candidates([row("a", "a", keyword_score=-1e308),
                                     row("b", "b", keyword_score=1e308)]), cfg)
    assert [x.upstream_score for x in result] == [1, 0]


def test_provider_retry_cache_and_limits():
    cfg = replace(ComponentDConfig(), rerank_max_candidates=2, retry_backoff_seconds=0)
    runtime = OptimizationRuntime(cfg)
    calls = []
    def scorer(q, text):
        calls.append(text)
        if len(calls) == 1:
            raise TransientProviderError("temporary")
        return 0.8
    pool = candidates([row("a", "a"), row("b", "b")])
    rerank("q", pool, cfg, scorer=scorer, runtime=runtime)
    rerank("q", pool, cfg, scorer=scorer, runtime=runtime)
    assert len(calls) == 3
    assert runtime.metrics()["reranker"]["retries"] == 1
    assert runtime.metrics()["reranker"]["cache_hits"] == 1
    with pytest.raises(ValueError, match="rerank_max_candidates"):
        rerank("q", candidates([row(str(i), str(i)) for i in range(3)]), cfg)


def test_fallback_and_bad_scores_are_distinct():
    pool = candidates([row("a", "same"), row("b", "same")])
    cfg = replace(ComponentDConfig(), allow_lexical_rerank_fallback=True)
    def unavailable(*args):
        raise TimeoutError("offline")
    result = rerank("same", pool, cfg, scorer=unavailable)
    assert all(x.fallback_used for x in result)
    with pytest.raises(ValueError, match="finite"):
        rerank("same", pool, cfg, scorer=lambda *_: float("nan"))
