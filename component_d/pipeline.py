"""Run Component D's evidence assessment pipeline."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Any

from .config import ComponentDConfig
from .contracts import EvidenceInput, EvidencePackage, ProcessingError, ProcessingStatus
from .optimization import ExecutionLimits, OptimizationRuntime
from .stages.evidence_models import QueryAspect
from .stages.stage1_validation import validate_candidates
from .stages.stage2_reranking import BatchRelevanceScorer, RelevanceScorer, adaptive_pool, rerank
from .stages.stage3_selection import ParentResolver, select_evidence
from .stages.stage4_authority import AuthorityPolicy, SourceRegistry, assess_authority
from .stages.stage5_conflicts import (
    ConflictScorer, EntityResolver, NLIProvider, analyze_evidence, literal_conflict,
)
from .stages.stage6_coverage import (
    BatchSupportVerifier, SupportVerifier, assess_coverage, plan_coverage,
)
from .stages.stage7_context import (
    CompressionValidator, ContextCompressor, PromptRenderer, TokenCounter, TokenizerCounter, count_tokens, pack_context,
)
from .stages.stage8_packaging import ScoreCalibrator, package_evidence


class _ObservedNLI:
    def __init__(self, provider, runtime):
        self.provider, self.runtime = provider, runtime

    def classify(self, pairs):
        return self.runtime.call("nli", lambda: tuple(self.provider.classify(pairs)),
                                 cache_key=(id(self.provider), tuple(pairs)))


class _ObservedSupport:
    def __init__(self, provider, runtime):
        self.provider, self.runtime = provider, runtime

    def assess_batch(self, pairs):
        def evaluate():
            if hasattr(self.provider, "assess_batch"):
                return tuple(self.provider.assess_batch(pairs))
            return tuple(self.provider(a, c) for a, c in pairs)

        key = (id(self.provider), tuple((a.model_dump_json(), c.model_dump_json()) for a, c in pairs))
        return self.runtime.call("support", evaluate, cache_key=key)


def assess(
    request: EvidenceInput,
    config: ComponentDConfig = ComponentDConfig(),
    *,
    relevance_scorer: RelevanceScorer | BatchRelevanceScorer | None = None,
    conflict_scorer: ConflictScorer = literal_conflict,
    parent_resolver: ParentResolver | None = None,
    compressor: ContextCompressor | None = None,
    source_registry: SourceRegistry | None = None,
    authority_policy: AuthorityPolicy | None = None,
    as_of: date | None = None,
    nli: NLIProvider | None = None,
    nli_compare_unmatched_subjects: bool = False,
    entity_resolver: EntityResolver | None = None,
    support_verifier: SupportVerifier | BatchSupportVerifier | None = None,
    token_counter: TokenCounter = count_tokens,
    prompt_renderer: PromptRenderer | None = None,
    compression_validator: CompressionValidator | None = None,
    calibrator: ScoreCalibrator | None = None,
    raw_candidates: Sequence[Any] | None = None,
    retrieval_strategy: str | None = None,
    query_requirements: Sequence[QueryAspect] | None = None,
    execution_limits: ExecutionLimits | None = None,
) -> EvidencePackage:
    """Assess one retrieval result. Provider operations must be idempotent."""
    runtime = OptimizationRuntime(config, limits=execution_limits)
    stage = "input"
    try:
        if request.upstream_error:
            return EvidencePackage(request_id=request.request_id,
                                   processing_status=ProcessingStatus.ERROR,
                                   error=request.upstream_error, warnings=request.upstream_warnings)
        if request.upstream_status == "error":
            return EvidencePackage(request_id=request.request_id, processing_status=ProcessingStatus.ERROR,
                error=ProcessingError(code="upstream_error", message="Component C reported an error",
                                      stage="component_c"), warnings=request.upstream_warnings)
        if request.upstream_status not in ("completed", "empty", "exhausted"):
            raise ValueError("Unrecognized upstream status")
        if raw_candidates is not None and request.candidates:
            raise ValueError("Provide typed candidates or raw candidates, not both")
        incoming = raw_candidates if raw_candidates is not None else request.candidates
        if request.upstream_status == "empty" and incoming:
            raise ValueError("Empty upstream status cannot contain candidates")
        if not request.original_query.strip():
            raise ValueError("Query must not be blank")
        if len(request.original_query) > config.max_query_chars:
            raise ValueError("Query exceeds max_query_chars")

        stage = "validation"
        validated = runtime.measure(stage, lambda: validate_candidates(
            incoming, config, retrieval_strategy=retrieval_strategy, retrieval_attempt=request.attempt))
        aspects = (tuple(query_requirements) if query_requirements is not None else
                   runtime.measure("query_planning", lambda: plan_coverage(request.original_query)))
        stage = "reranking"

        def rank(candidates):
            return rerank(request.original_query, candidates, config, scorer=relevance_scorer, runtime=runtime)

        ranked = runtime.measure(stage, lambda: rerank(request.original_query, validated.accepted,
            config, scorer=relevance_scorer, runtime=runtime, apply_adaptive=False))
        stage = "selection"

        def rank_parent(parent):
            checked = validate_candidates((parent,), config)
            if not checked.accepted:
                raise ValueError("Parent failed candidate validation")
            return rank(checked.accepted)[0]

        selected = runtime.measure(stage, lambda: select_evidence(
            adaptive_pool(ranked, config), config, parent_resolver=parent_resolver,
            parent_ranker=rank_parent, aspects=aspects))
        stage = "authority_conflicts"
        observed_nli = _ObservedNLI(nli, runtime) if nli else None
        authoritative, report = runtime.parallel((
            lambda: runtime.measure("authority", lambda: assess_authority(
                selected, config, registry=source_registry, as_of=as_of, policy=authority_policy)),
            lambda: runtime.measure("conflicts", lambda: analyze_evidence(
                ranked, config, scorer=conflict_scorer, nli=observed_nli,
                entity_resolver=entity_resolver, registry=source_registry,
                nli_compare_unmatched_subjects=nli_compare_unmatched_subjects)),
        ))
        stage = "coverage"
        verifier = _ObservedSupport(support_verifier, runtime) if support_verifier else None

        def coverage_for(items):
            return assess_coverage(aspects, items, report=report, verifier=verifier, config=config)

        coverage = runtime.measure(stage, lambda: coverage_for(authoritative))
        stage = "context"

        def counted(text):
            return runtime.call("token_count", lambda: token_counter(text), cache_key=(id(token_counter), text))

        def compressed(text, budget):
            return runtime.call("compression", lambda: compressor(text, budget),
                                cache_key=(id(compressor), text, budget))

        def validated_compression(original, rewritten):
            return runtime.call("compression_validation", lambda: compression_validator(original, rewritten),
                                cache_key=(id(compression_validator), original, rewritten))

        context = runtime.measure(stage, lambda: pack_context(
            authoritative, config, compressor=compressed if compressor else None,
            compression_validator=validated_compression if compression_validator else None,
            token_counter=counted, query=request.original_query, coverage=coverage, report=report,
            prompt_renderer=prompt_renderer, token_count_mode=(
                "approximate" if token_counter is count_tokens else
                "provided_tokenizer" if isinstance(token_counter, TokenizerCounter) else "provided")))
        delivered = {(item.citation.document_id, item.citation.document_version, item.citation.chunk_id): item.text
                     for item in context.items}
        packed_evidence = []
        for entry in authoritative:
            chunk = entry.ranked.chunk
            key = (chunk.document_id, chunk.document_version, chunk.chunk_id)
            if key in delivered:
                packed_chunk = chunk.model_copy(update={"text": delivered[key]})
                packed_ranked = entry.ranked.model_copy(update={"chunk": packed_chunk})
                packed_evidence.append(entry.model_copy(update={"ranked": packed_ranked}))
        if (any(item.truncated or item.compression == "overlap" for item in context.items)
                or len(packed_evidence) != len(authoritative)):
            coverage = runtime.measure("coverage_recheck", lambda: coverage_for(packed_evidence))

        stage = "packaging"
        warnings = (*request.upstream_warnings, *validated.warnings, *context.warnings)
        pool_truncated = len(ranked) < len(validated.accepted)
        if pool_truncated:
            warnings += ("reranking:conflict_pool_truncated",)
        if report.comparisons_skipped:
            warnings += (f"conflicts:comparisons_skipped:{report.comparisons_skipped}",)
        if any(item.fallback_used for item in ranked):
            warnings += ("reranking:lexical_fallback",)
        elif any(item.scoring_method == "lexical_baseline" for item in ranked):
            warnings += ("reranking:lexical_baseline",)
        if validated.rejected:
            warnings += (f"validation:rejected:{len(validated.rejected)}",)
        if any(item.truncated for item in context.items):
            warnings += ("context:truncated",)
        package = runtime.measure(stage, lambda: package_evidence(
            request.request_id, packed_evidence, coverage, report.conflicts, context, config,
            warnings=warnings, report=report, calibrator=calibrator, pool_truncated=pool_truncated,
            provenance_evidence=authoritative))
        return package.model_copy(update={"decision_details": {
            **package.decision_details, "execution_metrics": runtime.metrics()}})
    except Exception as exc:
        return EvidencePackage(
            request_id=request.request_id, processing_status=ProcessingStatus.ERROR,
            error=ProcessingError(code="assessment_failed", message=str(exc) or type(exc).__name__,
                                  stage=stage),
            decision_details={"execution_metrics": runtime.metrics()},
        )


def assess_component_c(payload: Any, config: ComponentDConfig = ComponentDConfig(), *,
                       original_query: str | None = None, attempt: int = 0,
                       **assessment_options: Any) -> EvidencePackage:
    """Assess a C envelope, isolating invalid records. Invalid envelopes raise."""
    from .adapters import extract_component_c_envelope
    data = payload if isinstance(payload, dict) else payload.to_dict()
    envelope, candidates = extract_component_c_envelope(data)
    request = EvidenceInput(
        request_id=envelope["request_id"],
        original_query=original_query if original_query is not None else envelope["original_query"],
        upstream_status=envelope["upstream_status"],
        upstream_status_reason=envelope["upstream_status_reason"],
        upstream_warnings=envelope["upstream_warnings"], upstream_error=envelope["upstream_error"],
        attempt=attempt,
    )
    return assess(request, config, raw_candidates=candidates,
                  retrieval_strategy=envelope["retrieval_strategy"], **assessment_options)
