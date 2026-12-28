from dataclasses import replace

import pytest

from component_d.config import ComponentDConfig
from component_d.contracts import CandidateChunk, RetrievalSignals
from component_d.stages.stage1_validation import validate_candidates
from component_d.stages.stage2_reranking import LLMReranker, rerank


def candidates(count=5):
    return validate_candidates([
        CandidateChunk(chunk_id=str(i), document_id=f"d{i}", text=f"passage {i}",
                       signals=RetrievalSignals(fused_rank=i + 1, vector_score=0.5,
                                                keyword_score=float(i * 10)))
        for i in range(count)
    ]).accepted


def test_batch_scoring_preserves_mapping_and_batch_sizes():
    calls = []

    def score(query, passages):
        calls.append((query, tuple(passages)))
        return [int(p.split()[-1]) / 10 for p in passages]

    config = replace(ComponentDConfig(), use_llm_reranker=True, rerank_batch_size=2,
                     adaptive_top_k=False, score_fusion_alpha=1)
    result = rerank("query", candidates(), config, scorer=LLMReranker(score))
    assert [len(p) for _, p in calls] == [2, 2, 1]
    assert [r.chunk.chunk_id for r in result] == ["4", "3", "2", "1", "0"]
    assert all(r.scoring_method == "llm" for r in result)


def test_normalized_fusion_and_missing_signals():
    config = replace(ComponentDConfig(), rank_signal_weight=0, vector_signal_weight=1,
                     keyword_signal_weight=1, score_fusion_alpha=0, adaptive_top_k=False)
    result = rerank("q", candidates(3), config, scorer=lambda *_: 0.5)
    assert [r.chunk.chunk_id for r in result] == ["2", "1", "0"]
    assert result[0].upstream_score == pytest.approx((0.75 + 1) / 2)
    empty = validate_candidates([CandidateChunk(chunk_id="a", document_id="d", text="x")])
    assert rerank("q", empty.accepted, config, scorer=lambda *_: 0.5)[0].upstream_score == 0


def test_adaptive_top_k_and_fixed_cap():
    config = replace(ComponentDConfig(), min_rerank_k=2, rerank_pool_size=4,
                     score_fusion_alpha=1, rerank_score_gap=0.3)
    scorer = lambda _, text: [1, 0.9, 0.4, 0.3, 0.1][int(text.split()[-1])]
    assert len(rerank("q", candidates(), config, scorer=scorer)) == 2
    assert len(rerank("q", candidates(), replace(config, adaptive_top_k=False), scorer=scorer)) == 4


@pytest.mark.parametrize("output", [[0.1], [0.1, float("nan")], [0.1, 2], [True, 0.1]])
def test_invalid_batch_results_fail(output):
    with pytest.raises(ValueError):
        rerank("q", candidates(2), scorer=LLMReranker(lambda *_: output))


def test_failure_is_explicit_and_fallback_is_opt_in():
    def unavailable(*_):
        raise RuntimeError("service unavailable")

    with pytest.raises(RuntimeError):
        rerank("q", candidates(2), scorer=unavailable)
    config = replace(ComponentDConfig(), allow_lexical_rerank_fallback=True)
    result = rerank("q", candidates(2), config, scorer=unavailable)
    assert all(r.fallback_used and r.scoring_method == "lexical_fallback" for r in result)


def test_llm_mode_requires_provider_and_empty_input_is_supported():
    with pytest.raises(ValueError, match="LLM"):
        rerank("q", (), replace(ComponentDConfig(), use_llm_reranker=True))
    assert rerank("q", ()) == ()
