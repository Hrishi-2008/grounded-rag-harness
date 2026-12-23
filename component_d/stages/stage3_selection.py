"""Select relevant, diverse evidence with maximal marginal relevance."""
from __future__ import annotations

from collections.abc import Callable, Sequence

from ..config import ComponentDConfig
from ..contracts import CandidateChunk
from .evidence_models import QueryAspect, RankedEvidence
from .stage2_reranking import terms

ParentResolver = Callable[[CandidateChunk], CandidateChunk | None]
ParentRanker = Callable[[CandidateChunk], RankedEvidence]


def select_evidence(
    candidates: Sequence[RankedEvidence],
    config: ComponentDConfig = ComponentDConfig(),
    *,
    parent_resolver: ParentResolver | None = None,
    parent_ranker: ParentRanker | None = None,
    aspects: Sequence[QueryAspect] = (),
) -> tuple[RankedEvidence, ...]:
    if config.enable_parent_expansion and (parent_resolver is None or parent_ranker is None):
        raise ValueError("Parent expansion requires a parent resolver and ranker")
    unique: dict[tuple[str, str, str], RankedEvidence] = {}
    for candidate in candidates:
        chunk = candidate.chunk
        key = (chunk.document_id, chunk.document_version, chunk.chunk_id)
        if key in unique:
            if unique[key].chunk != chunk:
                raise ValueError("Conflicting records share a chunk reference")
            continue
        unique[key] = candidate
    remaining = [c for c in unique.values() if c.relevance >= config.min_relevance_threshold]
    aspect_terms = [terms(a.text) for a in aspects if a.mandatory]

    def choose(pool: Sequence[RankedEvidence]) -> list[RankedEvidence]:
        remaining = list(pool)
        selected: list[RankedEvidence] = []
        tokens = {id(c): terms(c.chunk.text) for c in remaining}
        covered: set[int] = set()
        sources: set[str] = set()

        def utility(item: RankedEvidence) -> float:
            left = tokens[id(item)]
            overlap = max((len(left & tokens[id(other)]) / len(left | tokens[id(other)])
                           if left | tokens[id(other)] else 0.0 for other in selected), default=0.0)
            new = sum(bool(a) and len(a & left) / len(a) >= 0.6
                      for i, a in enumerate(aspect_terms) if i not in covered)
            coverage_bonus = new / len(aspect_terms) if aspect_terms else 0.0
            source_bonus = float(item.chunk.document_id not in sources)
            return (config.mmr_lambda * item.relevance - (1 - config.mmr_lambda) * overlap
                    + config.selection_coverage_weight * coverage_bonus
                    + config.selection_source_diversity_weight * source_bonus)

        while remaining and len(selected) < config.selection_top_k:
            best = max(remaining, key=utility)
            selected.append(best)
            remaining.remove(best)
            sources.add(best.chunk.document_id)
            covered.update(i for i, a in enumerate(aspect_terms)
                           if a and len(a & tokens[id(best)]) / len(a) >= 0.6)
        return selected

    chosen = choose(remaining)
    if config.enable_parent_expansion and parent_resolver and parent_ranker:
        seen = {(i.chunk.document_id, i.chunk.document_version, i.chunk.chunk_id) for i in remaining}
        expanded = list(remaining)
        for item in chosen:
            if not item.chunk.parent_id:
                continue
            parent = parent_resolver(item.chunk)
            if parent is None:
                continue
            if (parent.chunk_id != item.chunk.parent_id or parent.document_id != item.chunk.document_id
                    or parent.document_version != item.chunk.document_version):
                raise ValueError("Parent reference does not match child document and version")
            key = (parent.document_id, parent.document_version, parent.chunk_id)
            if key not in seen:
                ranked_parent = parent_ranker(parent)
                if ranked_parent.chunk != parent:
                    raise ValueError("Parent ranker returned a different chunk")
                if ranked_parent.relevance >= config.min_relevance_threshold:
                    expanded.append(ranked_parent)
                seen.add(key)
        chosen = choose(expanded)
    return tuple(item.model_copy(update={"selection_reason": "coverage_mmr_source_diversity"})
                 for item in chosen)
