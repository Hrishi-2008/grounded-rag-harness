"""Rank validated evidence using an injectable relevance scorer."""
from __future__ import annotations

import math
import re
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from functools import lru_cache
from numbers import Real
from pathlib import Path
from threading import Lock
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

    def __init__(self, model_path: str, *, device: str | None = None,
                 batch_size: int = 16, max_length: int = 512) -> None:
        if not Path(model_path).is_dir():
            raise ValueError("Cross-encoder model directory does not exist")
        from sentence_transformers import CrossEncoder
        import torch

        if batch_size <= 0 or max_length <= 0:
            raise ValueError("Model batch size and maximum length must be positive")
        self.batch_size = batch_size
        self.model = CrossEncoder(model_path, device=device, local_files_only=True, max_length=max_length)
        if getattr(self.model.model.config, "num_labels", None) != 1:
            raise ValueError("Cross-encoder must produce one relevance logit per pair")
        self.activation = torch.nn.Identity()

    def score_batch(self, query: str, passages: Sequence[str]) -> Sequence[float]:
        if not passages:
            return ()
        logits = self.model.predict(
            [(query, passage) for passage in passages],
            activation_fn=self.activation, show_progress_bar=False, batch_size=self.batch_size,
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


class BiEncoderReranker:
    """Opt-in cosine scorer for a caller-provided, local or otherwise bounded encoder.

    The encoder must return vectors in input order and be safe for concurrent calls.
    The instance cache is bounded and belongs to one fixed encoder revision.
    """

    def __init__(self, encode: Callable[[Sequence[str]], Sequence[Sequence[float]]], *,
                 batch_size: int = 16, cache_entries: int = 1024, max_dimensions: int = 8192) -> None:
        if any(type(v) is not int or v <= 0 for v in (batch_size, cache_entries, max_dimensions)):
            raise ValueError("Embedding limits must be positive integers")
        self.encode, self.batch_size = encode, batch_size
        self.cache_entries, self.max_dimensions = cache_entries, max_dimensions
        self._cache: OrderedDict[str, tuple[float, ...]] = OrderedDict()
        self._lock = Lock()

    def _vectors(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        found = {}
        with self._lock:
            for text in dict.fromkeys(texts):
                if text in self._cache:
                    found[text] = self._cache[text]
                    self._cache.move_to_end(text)
        missing = list(dict.fromkeys(text for text in texts if text not in found))
        for start in range(0, len(missing), self.batch_size):
            batch = missing[start:start + self.batch_size]
            vectors = list(self.encode(batch))
            if len(vectors) != len(batch):
                raise ValueError("Encoder returned an incorrect number of vectors")
            for text, vector in zip(batch, vectors, strict=True):
                if not 0 < len(vector) <= self.max_dimensions or any(
                    isinstance(x, bool) or not isinstance(x, Real) or not math.isfinite(x) for x in vector
                ):
                    raise ValueError("Encoder returned an invalid vector")
                norm = math.hypot(*vector)
                if not norm or not math.isfinite(norm):
                    raise ValueError("Encoder returned a zero or non-finite norm")
                found[text] = tuple(float(x) / norm for x in vector)
            with self._lock:
                for text in batch:
                    self._cache[text] = found[text]
                    self._cache.move_to_end(text)
                while len(self._cache) > self.cache_entries:
                    self._cache.popitem(last=False)
        return [found[text] for text in texts]

    def score_batch(self, query: str, passages: Sequence[str]) -> Sequence[float]:
        if not passages:
            return ()
        query_vector, *vectors = self._vectors((query, *passages))
        if any(len(v) != len(query_vector) for v in vectors):
            raise ValueError("Encoder returned inconsistent dimensions")
        return [max(0.0, min(1.0, (1 + sum(a * b for a, b in zip(query_vector, v, strict=True))) / 2))
                for v in vectors]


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
def _load_cross_encoder(path: str, device: str | None, batch_size: int, max_length: int) -> CrossEncoderReranker:
    return CrossEncoderReranker(path, device=device, batch_size=batch_size, max_length=max_length)


def terms(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", text.casefold(), re.UNICODE))


def lexical_relevance(query: str, text: str) -> float:
    """Deterministic query-term recall baseline."""
    query_terms = terms(query)
    return len(query_terms & terms(text)) / len(query_terms) if query_terms else 0.0


def query_features(query: str) -> tuple[str, ...]:
    """Small deterministic cues used only for evidence retention, never score boosts."""
    patterns = (("numeric", r"\b(how many|how much|number|percentage|amount|rate)\b"),
                ("temporal", r"\b(when|date|latest|current|before|after|effective|year)\b"),
                ("comparison", r"\b(compare|difference|versus|vs)\b"),
                ("definition", r"\b(define|definition|meaning|what is)\b"),
                ("technical", r"\b(api|protocol|algorithm|configuration|specification)\b"),
                ("multi_hop", r"\b(why|because|and then|relationship)\b"))
    return tuple(name for name, pattern in patterns if re.search(pattern, query, re.IGNORECASE))


def _upstream_scores(candidates: Sequence[ValidatedCandidate], config: ComponentDConfig) -> list[float]:
    signals = [c.chunk.signals for c in candidates]
    if config.upstream_fusion == "rrf":
        channels = []
        for attr, weight in (("vector_score", config.vector_signal_weight),
                             ("keyword_score", config.keyword_signal_weight)):
            values = [getattr(s, attr) for s in signals]
            if weight and any(v is not None for v in values):
                ranks = {}
                for rank, value in enumerate(sorted((v for v in values if v is not None), reverse=True), 1):
                    ranks.setdefault(value, rank)
                channels.append((values, ranks, weight))
        if channels:
            weight_sum = sum(weight for _, _, weight in channels)
            return [sum(weight * (config.rrf_k + 1) / (config.rrf_k + ranks[values[i]])
                        for values, ranks, weight in channels if values[i] is not None) / weight_sum
                    for i in range(len(signals))]
        return [(config.rrf_k + 1) / (config.rrf_k + s.fused_rank)
                if s.fused_rank is not None and config.rank_signal_weight else 0.0 for s in signals]
    keywords = [s.keyword_score for s in signals if s.keyword_score is not None]
    low, high = (min(keywords), max(keywords)) if keywords else (0.0, 0.0)
    scale = max(abs(low), abs(high), 1.0)
    result = []
    for s in signals:
        weighted = [(config.rank_signal_weight, 1.0 / s.fused_rank if s.fused_rank else 0.0)] if config.rank_signal_weight else []
        if s.vector_score is not None and config.vector_signal_weight:
            if not -1 <= s.vector_score <= 1:
                raise ValueError("Vector score must be cosine similarity in [-1, 1]")
            weighted.append((config.vector_signal_weight, (s.vector_score + 1) / 2))
        if s.keyword_score is not None and config.keyword_signal_weight:
            normalized = ((s.keyword_score / scale - low / scale) / (high / scale - low / scale)
                          if high > low else 0.5)
            weighted.append((config.keyword_signal_weight, normalized))
        total = sum(w for w, _ in weighted)
        result.append(sum(w * v for w, v in weighted) / total if total else 0.0)
    return result


def _retained_pool(ordered: Sequence[RankedEvidence], query: str, config: ComponentDConfig) -> tuple[RankedEvidence, ...]:
    limit = config.rerank_pool_size
    if len(ordered) <= limit:
        return tuple(ordered)
    reserve = min(config.rerank_evidence_reserve, limit // 4)
    if not reserve:
        return tuple(ordered[:limit])
    chosen = list(ordered[:limit - reserve])
    remaining = list(ordered[limit - reserve:])
    features = query_features(query)
    markers = {"numeric": r"\d", "temporal": r"\b(19\d\d|20\d\d|effective|expires|since|until)\b",
               "comparison": r"\b(however|whereas|than|not|except)\b",
               "definition": r"\b(is|means|defined)\b", "technical": r"[=/]|\b(protocol|api)\b",
               "multi_hop": r"\b(because|requires|depends)\b"}
    def identity(e):
        c = e.chunk
        return c.document_id, c.document_version, c.chunk_id
    cues = {identity(e): sum(bool(re.search(markers[f], e.chunk.text, re.IGNORECASE)) for f in features)
            for e in remaining} if features else {}
    for _ in range(reserve):
        ids = {identity(e) for e in chosen}
        docs = {e.chunk.document_id for e in chosen}
        links = {(e.chunk.document_id, e.chunk.document_version, e.chunk.parent_id)
                 for e in chosen if e.chunk.parent_id}
        versions = {(e.chunk.document_id, e.chunk.document_version) for e in chosen}
        def priority(e):
            c = e.chunk
            linked = identity(e) in links or (c.parent_id and (c.document_id, c.document_version, c.parent_id) in ids)
            version = c.document_id in docs and (c.document_id, c.document_version) not in versions
            relevant = e.relevance >= config.min_relevance_threshold
            return (bool(linked), bool(version), relevant and c.document_id not in docs,
                    relevant * cues.get(identity(e), 0), e.relevance)
        best = max(range(len(remaining)), key=lambda i: priority(remaining[i]))
        chosen.append(remaining.pop(best))
    return tuple(sorted(chosen, key=lambda e: (-e.relevance, *identity(e))))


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
    if len(candidates) > config.rerank_max_candidates:
        raise ValueError("Candidate count exceeds rerank_max_candidates")
    if len(query) > config.max_query_chars:
        raise ValueError("Query exceeds max_query_chars")
    if not candidates:
        return ()
    if scorer is None and config.cross_encoder_model_path:
        try:
            scorer = _load_cross_encoder(config.cross_encoder_model_path, config.cross_encoder_device,
                                         config.rerank_batch_size, config.cross_encoder_max_length)
        except Exception:
            if not config.allow_lexical_rerank_fallback:
                raise
            scorer = lexical_relevance
            load_fallback = True
        else:
            load_fallback = False
    else:
        load_fallback = False
    method = ("lexical_fallback" if load_fallback else "bi_encoder" if isinstance(scorer, BiEncoderReranker)
              else "llm" if config.use_llm_reranker else "cross_encoder"
              if isinstance(scorer, CrossEncoderReranker) else "injected"
              if scorer is not None else "lexical_baseline")
    values: list[float] = []
    fallback = load_fallback
    try:
        unique_passages = tuple(dict.fromkeys(c.chunk.text for c in candidates))
        batches = [unique_passages[start:start + config.rerank_batch_size]
                   for start in range(0, len(unique_passages), config.rerank_batch_size)]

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
        values = [lexical_relevance(query, passage) for passage in unique_passages]
        method, fallback = "lexical_fallback", True
        if runtime:
            runtime.event("reranker", "fallbacks")

    value_by_text = dict(zip(unique_passages, values, strict=True))
    upstream_scores = _upstream_scores(candidates, config)
    ranked = []
    for candidate, upstream in zip(candidates, upstream_scores, strict=True):
        value = value_by_text[candidate.chunk.text]
        relevance = config.score_fusion_alpha * value + (1 - config.score_fusion_alpha) * upstream
        ranked.append(RankedEvidence(chunk=candidate.chunk, relevance=relevance,
                                     reranker_score=value, upstream_score=upstream,
                                     scoring_method=method, fallback_used=fallback))
    ordered = sorted(ranked, key=lambda item: (-item.relevance, item.chunk.document_id,
                                                item.chunk.document_version, item.chunk.chunk_id))
    ordered = _retained_pool(ordered, query, config)
    return adaptive_pool(ordered, config) if apply_adaptive else tuple(ordered)


def adaptive_pool(ordered: Sequence[RankedEvidence], config: ComponentDConfig) -> tuple[RankedEvidence, ...]:
    """Limit the selection path without discarding the conflict-analysis pool."""
    if config.adaptive_top_k:
        for k in range(min(config.min_rerank_k, len(ordered)), len(ordered)):
            gap = ordered[k - 1].relevance - ordered[k].relevance
            if gap > 0 and gap >= config.rerank_score_gap:
                return tuple(ordered[:k])
    return tuple(ordered)
