"""Select bounded, diverse evidence without deciding final sufficiency."""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from ..config import ComponentDConfig
from ..contracts import CandidateChunk
from .evidence_models import QueryAspect, RankedEvidence, SourceRecord
from .stage2_reranking import terms
from .stage4_authority import registered_level
from .stage7_context import count_tokens

ParentResolver = Callable[[CandidateChunk], CandidateChunk | None]
ParentRanker = Callable[[CandidateChunk], RankedEvidence]


@dataclass(frozen=True)
class SelectionResult:
    selected: tuple[RankedEvidence, ...]
    expanded: tuple[RankedEvidence, ...]
    warnings: tuple[str, ...]
    similarity_comparisons: int
    estimated_tokens: int


def _identity(c: CandidateChunk) -> tuple[str, str, str]:
    return c.document_id, c.document_version, c.chunk_id


def _contrast(text: str) -> tuple[tuple[str, ...], bool]:
    return tuple(re.findall(r"\b\d+(?:\.\d+)?\b", text)), bool(
        re.search(r"\b(not|never|no|without|prohibited)\b", text, re.IGNORECASE))


def reserve_authority_candidates(base: Sequence[RankedEvidence], ranked: Sequence[RankedEvidence],
                                registry: Mapping[tuple[str, str], SourceRecord] | None,
                                ranking: Mapping[str, int], config: ComponentDConfig,
                                categories: Mapping[str, str] | None = None) -> tuple[RankedEvidence, ...]:
    """Recover a few relevant, highest-policy-tier sources from adaptive pruning."""
    if not registry or not ranking or not config.selection_authority_reserve:
        return tuple(base)
    present = {_identity(e.chunk) for e in base}
    top = min(ranking.values())
    eligible = []
    for e in ranked:
        c = e.chunk
        record = registry.get((c.document_id, c.document_version))
        if (_identity(c) not in present and e.relevance >= config.min_relevance_threshold and record
                and (record.document_id, record.document_version) == (c.document_id, c.document_version)
                and registered_level(record, ranking, categories) != "unknown"
                and ranking.get(registered_level(record, ranking, categories)) == top):
            eligible.append(e)
    eligible.sort(key=lambda e: (-e.relevance, *_identity(e.chunk)))
    return (*base, *eligible[:config.selection_authority_reserve])


def select_evidence(
    candidates: Sequence[RankedEvidence],
    config: ComponentDConfig = ComponentDConfig(),
    *,
    parent_resolver: ParentResolver | None = None,
    parent_ranker: ParentRanker | None = None,
    aspects: Sequence[QueryAspect] = (),
    source_registry: Mapping[tuple[str, str], SourceRecord] | None = None,
    authority_ranking: Mapping[str, int] | None = None,
    authority_categories: Mapping[str, str] | None = None,
    token_budget: int | None = None,
) -> tuple[RankedEvidence, ...]:
    return select_evidence_with_report(candidates, config, parent_resolver=parent_resolver,
        parent_ranker=parent_ranker, aspects=aspects, source_registry=source_registry,
        authority_ranking=authority_ranking, authority_categories=authority_categories, token_budget=token_budget).selected


def select_evidence_with_report(
    candidates: Sequence[RankedEvidence], config: ComponentDConfig = ComponentDConfig(), *,
    parent_resolver: ParentResolver | None = None, parent_ranker: ParentRanker | None = None,
    aspects: Sequence[QueryAspect] = (),
    source_registry: Mapping[tuple[str, str], SourceRecord] | None = None,
    authority_ranking: Mapping[str, int] | None = None, token_budget: int | None = None,
    authority_categories: Mapping[str, str] | None = None,
) -> SelectionResult:
    if config.enable_parent_expansion and (parent_resolver is None or parent_ranker is None):
        raise ValueError("Parent expansion requires a parent resolver and ranker")
    if token_budget is not None and (type(token_budget) is not int or token_budget < 0):
        raise ValueError("Selection token budget must be a non-negative integer or None")
    if len(candidates) > config.rerank_max_candidates:
        raise ValueError("Selection input exceeds rerank_max_candidates")
    unique: dict[tuple[str, str, str], RankedEvidence] = {}
    for candidate in candidates:
        chunk = candidate.chunk
        key = (chunk.document_id, chunk.document_version, chunk.chunk_id)
        if key in unique:
            if unique[key].chunk != chunk:
                raise ValueError("Conflicting records share a chunk reference")
            continue
        unique[key] = candidate
    warnings: list[str] = []
    ordered = sorted(unique.values(), key=lambda e: (-e.relevance, *_identity(e.chunk)))
    if len(ordered) > config.selection_candidate_budget:
        warnings.append("selection:candidate_budget_exhausted")
    pool = [e for e in ordered[:config.selection_candidate_budget] if e.relevance >= config.min_relevance_threshold]
    links = {_identity(e.chunk): e.chunk.parent_id for e in pool}
    visited: set[tuple[str, str, str]] = set()
    for start in links:
        path: set[tuple[str, str, str]] = set()
        current = start
        while current in links and current not in visited and current not in path:
            path.add(current)
            parent = links[current]
            if not parent:
                break
            current = (current[0], current[1], parent)
        if current in path and links[current]:
            warnings.append("selection:parent_cycle")
        visited.update(path)
    mandatory = [a for a in aspects if a.mandatory]
    if len(mandatory) > config.selection_max_requirements:
        warnings.append("selection:requirement_hints_truncated")
    mandatory = mandatory[:config.selection_max_requirements]
    aspect_terms = [(terms(a.text), a.weight) for a in mandatory]
    total_weight = sum(w for _, w in aspect_terms)
    ranking = authority_ranking if authority_ranking is not None else config.authority_ranking
    rank_low, rank_high = min(ranking.values(), default=0), max(ranking.values(), default=0)
    comparisons = 0
    cache: dict[tuple[tuple[str, str, str], tuple[str, str, str]], float] = {}

    def choose(entries: Sequence[RankedEvidence]) -> tuple[list[RankedEvidence], int]:
        nonlocal comparisons
        remaining = list(entries)
        selected: list[RankedEvidence] = []
        words = {_identity(e.chunk): terms(e.chunk.text) for e in remaining}
        contrast = {_identity(e.chunk): _contrast(e.chunk.text) for e in remaining}
        costs = {_identity(e.chunk): count_tokens(e.chunk.text) +
                 count_tokens(f"[1] {e.chunk.document_id} v{e.chunk.document_version}") for e in remaining}
        covers = {_identity(e.chunk): {i for i, (a, _) in enumerate(aspect_terms)
                  if a and len(a & words[_identity(e.chunk)]) / len(a) >= 0.6} for e in remaining}
        covered: set[int] = set()
        docs, origins, versions = set(), set(), set()
        redundancy = {key: 0.0 for key in words}
        contrast_hints = set()
        used = 0

        def origin(c: CandidateChunk) -> str:
            value = c.provenance.get("source_id")
            return value if isinstance(value, str) and value else c.document_id

        def authority(c: CandidateChunk) -> float:
            record = source_registry.get((c.document_id, c.document_version)) if source_registry else None
            if not record or (record.document_id, record.document_version) != (c.document_id, c.document_version):
                return 0.0
            level = registered_level(record, ranking, authority_categories)
            rank = ranking.get(level)
            if rank is None or level == "unknown":
                return 0.0
            return 1.0 if rank_high == rank_low else (rank_high - rank) / (rank_high - rank_low)

        def utility(e: RankedEvidence) -> float:
            c, key = e.chunk, _identity(e.chunk)
            gain = sum(aspect_terms[i][1] for i in covers[key] - covered) / total_weight if total_weight else 0.0
            cost = min(1.0, costs[key] / token_budget) if token_budget else 0.0
            return (config.mmr_lambda * e.relevance - (1 - config.mmr_lambda) * redundancy[key]
                    + config.selection_coverage_weight * gain
                    + config.selection_source_diversity_weight * float(c.document_id not in docs)
                    + config.selection_version_weight * float(c.document_id in docs and
                        (c.document_id, c.document_version) not in versions)
                    + config.selection_version_weight * float(origin(c) not in origins)
                    + config.selection_authority_weight * authority(c)
                    + config.selection_contrast_weight * float(key in contrast_hints)
                    - config.selection_token_cost_weight * cost)

        while remaining and len(selected) < config.selection_top_k:
            if token_budget == 0:
                break
            fitting = [e for e in remaining if token_budget is None or used + costs[_identity(e.chunk)] <= token_budget]
            choices = fitting
            overflow = False
            if token_budget is not None:
                fitting_keys = {_identity(e.chunk) for e in fitting}
                fit_coverage = set().union(*(covers[_identity(e.chunk)] for e in fitting)) if fitting else set()
                needed = [e for e in remaining if covers[_identity(e.chunk)] - covered - fit_coverage]
                # Retain a possible numeric/negation alternative even if its
                # estimated cost exceeds the soft budget. Stage 5 decides conflicts.
                protected = [e for e in remaining if _identity(e.chunk) not in fitting_keys and any(
                    contrast[_identity(e.chunk)] != contrast[_identity(s.chunk)] and
                    cache.get(tuple(sorted((_identity(e.chunk), _identity(s.chunk)))), 0.0) >= 0.3
                    for s in selected)]
                if protected:
                    choices, overflow = protected, True
                elif needed and not any(covers[_identity(e.chunk)] - covered for e in fitting):
                    choices, overflow = needed, True
                elif not fitting and not selected:
                    choices, overflow = remaining, True
                elif not fitting:
                    break
            if not choices:
                break
            best = min(choices, key=lambda e: (-utility(e), -e.relevance, *_identity(e.chunk)))
            if (config.selection_adaptive_top_k and len(selected) >= config.selection_min_k
                    and len(covered) == len(aspect_terms) and utility(best) <= config.selection_min_marginal_gain):
                warnings.append("selection:adaptive_stop")
                break
            selected.append(best)
            remaining.remove(best)
            key = _identity(best.chunk)
            used += costs[key]
            covered.update(covers[key])
            docs.add(best.chunk.document_id)
            origins.add(origin(best.chunk))
            versions.add(key[:2])
            if overflow:
                warnings.append("selection:estimated_token_overflow")
                if len(selected) > 1:
                    break
            if len(selected) >= config.selection_top_k:
                break
            for other in remaining:
                other_key = _identity(other.chunk)
                pair = tuple(sorted((key, other_key)))
                if pair not in cache:
                    if comparisons >= config.selection_max_similarity_comparisons:
                        if "selection:similarity_budget_exhausted" not in warnings:
                            warnings.append("selection:similarity_budget_exhausted")
                        continue
                    left, right = words[key], words[other_key]
                    similarity = len(left & right) / len(left | right) if left or right else 0.0
                    if contrast[key] != contrast[other_key]:
                        similarity *= 0.5
                    if key[0] == other_key[0] and key[1] != other_key[1]:
                        similarity *= 0.5  # Versions are distinct evidence, even with identical text.
                    cache[pair] = similarity
                    comparisons += 1
                redundancy[other_key] = max(redundancy[other_key], cache[pair])
                if contrast[key] != contrast[other_key] and cache[pair] >= 0.3:
                    contrast_hints.add(other_key)
        return selected, used

    chosen, used = choose(pool)
    expanded: list[RankedEvidence] = []
    if config.enable_parent_expansion and parent_resolver and parent_ranker:
        known = {_identity(e.chunk): e for e in pool}
        attempted: set[tuple[str, str, str]] = set()
        for item in chosen:
            c = item.chunk
            if not c.parent_id:
                continue
            key = (c.document_id, c.document_version, c.parent_id)
            if key in attempted or key in known:
                continue
            if len(attempted) >= config.selection_max_parent_resolutions or len(known) >= config.selection_candidate_budget:
                warnings.append("selection:parent_budget_exhausted")
                break
            attempted.add(key)
            parent = parent_resolver(c)
            if parent is None:
                continue
            if _identity(parent) != key:
                raise ValueError("Parent reference does not match child document and version")
            # Follow known links only. Never recursively resolve ancestors.
            cursor, trail = parent, {_identity(c)}
            while cursor is not None and _identity(cursor) not in trail:
                trail.add(_identity(cursor))
                next_key = (cursor.document_id, cursor.document_version, cursor.parent_id)
                cursor = (cursor if next_key == _identity(cursor) else
                          known[next_key].chunk if next_key in known else None)
            if cursor is not None:
                warnings.append("selection:parent_cycle")
                continue
            ranked_parent = parent_ranker(parent)
            if ranked_parent.chunk != parent:
                raise ValueError("Parent ranker returned a different chunk")
            known[key] = ranked_parent
            expanded.append(ranked_parent)  # retain even below selection threshold for conflict analysis
        eligible = [e for e in expanded if e.relevance >= config.min_relevance_threshold]
        if eligible:
            chosen, used = choose([*pool, *eligible])
    selected = tuple(e.model_copy(update={"selection_reason": "bounded_mmr_coverage_authority"}) for e in chosen)
    return SelectionResult(selected, tuple(expanded), tuple(dict.fromkeys(warnings)), comparisons, used)
