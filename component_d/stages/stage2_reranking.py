"""Rank validated evidence using an injectable relevance scorer."""
from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from ..config import ComponentDConfig
from ..optimization import OptimizationRuntime
from .evidence_models import RankedEvidence
from .stage1_validation import ValidatedCandidate

RelevanceScorer = Callable[[str, str], float]


class BatchRelevanceScorer(Protocol):
    def score_batch(self, query: str, passages: Sequence[str]) -> Sequence[float]: ...


class CrossEncoderReranker:
    """Optional local Sentence Transformers cross-encoder provider.

    The model directory must already exist. Loading is explicit and never
    downloads model files. Single-logit outputs are converted with sigmoid.
    """

    def __init__(self, model_path: str, *, device: str | None = None) -> None:
        if not Path(model_path).is_dir():
            raise ValueError("Cross-encoder model directory does not exist")
        from sentence_transformers import CrossEncoder
        import torch

        self.model = CrossEncoder(model_path, device=device, local_files_only=True)
        if getattr(self.model.model.config, "num_labels", None) != 1:
            raise ValueError("Cross-encoder must produce one relevance logit per pair")
        self.activation = torch.nn.Identity()

    def score_batch(self, query: str, passages: Sequence[str]) -> Sequence[float]:
        if not passages:
            return ()
        logits = self.model.predict(
            [(query, passage) for passage in passages],
            activation_fn=self.activation, show_progress_bar=False,
        )
        if len(logits) != len(passages):
            raise ValueError("Cross-encoder returned an incorrect number of logits")
        result = []
        for logit in logits:
            value = float(logit)
            if not math.isfinite(value):
                raise ValueError("Cross-encoder returned a non-finite logit")
            result.append(1 / (1 + math.exp(-value)) if value >= 0
                          else math.exp(value) / (1 + math.exp(value)))
        return result


class LLMReranker:
    """Adapter for a caller-supplied batch LLM scoring service.

    The service returns one normalized relevance score per passage in order.
    Model selection and service invocation belong to the caller.
    """

    def __init__(self, score_batch: Callable[[str, Sequence[str]], Sequence[float]]) -> None:
        self._score_batch = score_batch

    def score_batch(self, query: str, passages: Sequence[str]) -> Sequence[float]:
        return self._score_batch(query, passages)


class GlossaryReranker:
    """Optional domain-term normalization for a transparent lexical baseline.

    Aliases are supplied and reviewed by the caller. This is not a semantic
    model and cannot resolve ambiguity or establish evidence support.
    """

    def __init__(self, aliases: Mapping[str, Sequence[str]]) -> None:
        self.aliases = {}
        for canonical, variants in aliases.items():
            for term in (canonical, *variants):
                normalized = " ".join(term.casefold().split())
                if not normalized:
                    raise ValueError("Glossary terms must not be blank")
                if normalized in self.aliases and self.aliases[normalized] != canonical:
                    raise ValueError("Glossary alias has multiple meanings")
                self.aliases[normalized] = canonical
        alternatives = sorted(self.aliases, key=lambda term: (-len(term), term))
        self.pattern = (re.compile(r"(?<!\w)(?:" + "|".join(
            re.escape(term) for term in alternatives) + r")(?!\w)")
            if alternatives else None)

    def _terms(self, text: str) -> set[str]:
        normalized = " ".join(text.casefold().split())
        if not self.pattern:
            return terms(normalized)
        found = set()

        def replace_term(match):
            found.add("concept:" + self.aliases[match.group().casefold()])
            return " "

        remainder = self.pattern.sub(replace_term, normalized)
        return found | terms(remainder)

    def score_batch(self, query: str, passages: Sequence[str]) -> Sequence[float]:
        query_terms = self._terms(query)
        return [len(query_terms & self._terms(passage)) / len(query_terms) if query_terms else 0.0
                for passage in passages]


@lru_cache(maxsize=2)
def _load_cross_encoder(path: str, device: str | None) -> CrossEncoderReranker:
    return CrossEncoderReranker(path, device=device)


def terms(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", text.casefold(), re.UNICODE))


def lexical_relevance(query: str, text: str) -> float:
    """Deterministic query-term recall baseline."""
    query_terms = terms(query)
    return len(query_terms & terms(text)) / len(query_terms) if query_terms else 0.0


def rerank(
    query: str,
    candidates: Sequence[ValidatedCandidate],
    config: ComponentDConfig = ComponentDConfig(),
    *,
    scorer: RelevanceScorer | BatchRelevanceScorer | None = None,
    runtime: OptimizationRuntime | None = None,
    apply_adaptive: bool = True,
) -> tuple[RankedEvidence, ...]:
    """Batch query-passage scoring, normalized fusion, and adaptive pool selection."""
    if config.use_llm_reranker and scorer is None:
        raise ValueError("An LLM reranker must be supplied when enabled")
    if not candidates:
        return ()
    if scorer is None and config.cross_encoder_model_path:
        try:
            scorer = _load_cross_encoder(config.cross_encoder_model_path, config.cross_encoder_device)
        except Exception:
            if not config.allow_lexical_rerank_fallback:
                raise
            scorer = lexical_relevance
            load_fallback = True
        else:
            load_fallback = False
    else:
        load_fallback = False
    method = ("lexical_fallback" if load_fallback else "llm" if config.use_llm_reranker else "cross_encoder"
              if isinstance(scorer, CrossEncoderReranker) else "injected"
              if scorer is not None else "lexical_baseline")
    values: list[float] = []
    fallback = load_fallback
    try:
        batches = [tuple(c.chunk.text for c in candidates[start:start + config.rerank_batch_size])
                   for start in range(0, len(candidates), config.rerank_batch_size)]

        def evaluate(passages):
            def score_passages():
                if scorer is None:
                    return tuple(lexical_relevance(query, text) for text in passages)
                if hasattr(scorer, "score_batch"):
                    return tuple(scorer.score_batch(query, passages))
                return tuple(scorer(query, text) for text in passages)

            return (runtime.call("reranker", score_passages,
                     cache_key=(method, id(scorer), query, tuple(passages)))
                     if runtime else score_passages())

        # Providers used with parallel inference must support concurrent calls.
        if runtime and hasattr(scorer, "score_batch") and len(batches) > 1:
            results = runtime.parallel(tuple(lambda batch=batch: evaluate(batch) for batch in batches))
        else:
            results = tuple(evaluate(batch) for batch in batches)
        for passages, batch in zip(batches, results, strict=True):
            if len(batch) != len(passages):
                raise ValueError("Reranker returned an incorrect number of scores")
            if any(isinstance(v, bool) or not isinstance(v, (int, float))
                   or not 0 <= v <= 1 or not math.isfinite(v) for v in batch):
                raise ValueError("Reranker score must be a finite number between 0 and 1")
            values.extend(batch)
    except ValueError:
        raise
    except Exception:
        if not config.allow_lexical_rerank_fallback or scorer is None:
            raise
        values = [lexical_relevance(query, c.chunk.text) for c in candidates]
        method, fallback = "lexical_fallback", True
        if runtime:
            runtime.event("reranker", "fallbacks")

    keywords = [c.chunk.signals.keyword_score for c in candidates
                if c.chunk.signals.keyword_score is not None]
    low, high = (min(keywords), max(keywords)) if keywords else (0.0, 0.0)
    ranked = []
    for index, (candidate, value) in enumerate(zip(candidates, values, strict=True)):
        signals = candidate.chunk.signals
        rank = signals.fused_rank or index + 1
        weighted = [(config.rank_signal_weight, 1.0 / rank)]
        if signals.vector_score is not None and config.vector_signal_weight:
            if not -1 <= signals.vector_score <= 1:
                raise ValueError("Vector score must be cosine similarity in [-1, 1]")
            weighted.append((config.vector_signal_weight, (signals.vector_score + 1) / 2))
        if signals.keyword_score is not None and config.keyword_signal_weight:
            normalized = (signals.keyword_score - low) / (high - low) if high > low else 0.5
            weighted.append((config.keyword_signal_weight, normalized))
        weight_sum = sum(w for w, _ in weighted)
        upstream = sum(w * v for w, v in weighted) / weight_sum if weight_sum else 0.0
        relevance = config.score_fusion_alpha * value + (1 - config.score_fusion_alpha) * upstream
        ranked.append(RankedEvidence(chunk=candidate.chunk, relevance=relevance,
                                     reranker_score=value, upstream_score=upstream,
                                     scoring_method=method, fallback_used=fallback))
    ordered = sorted(ranked, key=lambda item: -item.relevance)[:config.rerank_pool_size]
    return adaptive_pool(ordered, config) if apply_adaptive else tuple(ordered)


def adaptive_pool(ordered: Sequence[RankedEvidence], config: ComponentDConfig) -> tuple[RankedEvidence, ...]:
    """Limit the selection path without discarding the conflict-analysis pool."""
    if config.adaptive_top_k:
        for k in range(min(config.min_rerank_k, len(ordered)), len(ordered)):
            gap = ordered[k - 1].relevance - ordered[k].relevance
            if gap > 0 and gap >= config.rerank_score_gap:
                return tuple(ordered[:k])
    return tuple(ordered)
