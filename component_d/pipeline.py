"""Run Component D's evidence assessment pipeline."""
from __future__ import annotations

from collections.abc import Sequence
from collections.abc import Callable
from collections import Counter
from datetime import date
from itertools import islice
from typing import Any

from .config import ComponentDConfig
from .contracts import EvidenceInput, EvidencePackage, ProcessingError, ProcessingStatus
from .optimization import (ExecutionCancelled, ExecutionControl, ExecutionDeadlineExceeded,
                           ExecutionLimits, OptimizationRuntime)
from .optimization.runtime import ProviderLimitError, TransientProviderError
from .observability import PipelineObserver
from .stages.evidence_models import QueryAspect, RankedEvidence
from .stages.stage1_validation import ValidationCompleteness, validate_candidates
from .stages.stage2_reranking import BatchRelevanceScorer, RelevanceScorer, adaptive_pool, rerank
from .stages.stage3_selection import ParentResolver, reserve_authority_candidates, select_evidence_with_report
from .stages.stage4_authority import AuthorityPolicy, SourceRegistry, TemporalMode, assess_authority
from .stages.stage5_conflicts import (
    ConflictScorer, EntityResolver, NLIProvider, analyze_evidence, coverage_gaps, literal_conflict,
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
        return self.runtime.call("nli", lambda: tuple(islice(self.provider.classify(pairs), len(pairs) + 1)),
                                 cache_key=(id(self.provider), tuple(pairs)))


class _ObservedSupport:
    def __init__(self, provider, runtime):
        self.provider, self.runtime = provider, runtime

    def assess_batch(self, pairs):
        def evaluate():
            if hasattr(self.provider, "assess_batch"):
                return tuple(islice(self.provider.assess_batch(pairs), len(pairs) + 1))
            return tuple(self.provider(a, c) for a, c in pairs)

        key = (id(self.provider), tuple((a.model_dump_json(), c.model_dump_json()) for a, c in pairs))
        return self.runtime.call("support", evaluate, cache_key=key)


def _conflict_pool(ranked: Sequence[RankedEvidence], selected: Sequence[RankedEvidence]) -> tuple[RankedEvidence, ...]:
    """Retain ranked order, then append newly selected parents once per source identity."""
    pool: dict[tuple[str, str, str], RankedEvidence] = {}
    for entry in (*ranked, *selected):
        c = entry.chunk
        key = (c.document_id, c.document_version, c.chunk_id)
        if key in pool:
            previous = pool[key].chunk
            if (previous.text, previous.page_number, previous.parent_id, previous.section_path,
                previous.provenance, previous.metadata) != (
                    c.text, c.page_number, c.parent_id, c.section_path, c.provenance, c.metadata):
                raise ValueError("Conflicting source records in conflict analysis pool")
        else:
            pool[key] = entry
    return tuple(pool.values())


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
    temporal_mode: TemporalMode = "unspecified",
    nli: NLIProvider | None = None,
    nli_compare_unmatched_subjects: bool = False,
    entity_resolver: EntityResolver | None = None,
    support_verifier: SupportVerifier | BatchSupportVerifier | None = None,
    token_counter: TokenCounter = count_tokens,
    verification_token_counter: TokenCounter | None = None,
    prompt_renderer: PromptRenderer | None = None,
    compression_validator: CompressionValidator | None = None,
    calibrator: ScoreCalibrator | None = None,
    raw_candidates: Sequence[Any] | None = None,
    retrieval_strategy: str | None = None,
    query_requirements: Sequence[QueryAspect] | None = None,
    execution_limits: ExecutionLimits | None = None,
    execution_control: ExecutionControl | None = None,
    trace_sink: Callable[[dict], None] | None = None,
) -> EvidencePackage:
    """Assess one retrieval result. Provider operations must be idempotent."""
    observer = PipelineObserver(request.request_id, config, trace_sink) if config.enable_observability else None
    runtime = OptimizationRuntime(config, limits=execution_limits, observer=observer, control=execution_control)
    if observer:
        observer.emit("pipeline_start", "pipeline")

    def finish(package):
        if not observer:
            return package
        status = package.evidence_status.value if package.evidence_status else "processing_error"
        trace = observer.finish(status)
        return package.model_copy(update={"decision_details": {**package.decision_details, "observability": trace}})

    stage = "input"
    try:
        if execution_control:
            execution_control.checkpoint()
        if request.upstream_error:
            return finish(EvidencePackage(request_id=request.request_id,
                                   processing_status=ProcessingStatus.ERROR,
                                   error=request.upstream_error, warnings=request.upstream_warnings))
        if request.upstream_status == "error":
            return finish(EvidencePackage(request_id=request.request_id, processing_status=ProcessingStatus.ERROR,
                error=ProcessingError(code="upstream_error", message="Component C reported an error",
                                      stage="component_c"), warnings=request.upstream_warnings))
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
        if observer:
            observer.summary("validation", input_count=len(incoming), valid=len(validated.accepted),
                             invalid=len(validated.rejected), duplicates=len(validated.exact_duplicates))
        aspects = (tuple(query_requirements) if query_requirements is not None else
                   runtime.measure("query_planning", lambda: plan_coverage(request.original_query)))
        stage = "reranking"

        def rank(candidates):
            return rerank(request.original_query, candidates, config, scorer=relevance_scorer, runtime=runtime)

        ranked = runtime.measure(stage, lambda: rerank(request.original_query, validated.accepted,
            config, scorer=relevance_scorer, runtime=runtime, apply_adaptive=False))
        if observer:
            observer.summary("reranking", candidates=len(validated.accepted), ranked=len(ranked),
                             reduced=len(validated.accepted) - len(ranked),
                             fallback_count=sum(e.fallback_used for e in ranked))
        stage = "selection"

        def rank_parent(parent):
            checked = validate_candidates((parent,), config)
            if not checked.accepted:
                raise ValueError("Parent failed candidate validation")
            return rank(checked.accepted)[0]

        def resolve_parent(child):
            return runtime.call("parent", lambda: parent_resolver(child), cache_key=(
                id(parent_resolver), child.document_id, child.document_version, child.parent_id))

        selection = runtime.measure(stage, lambda: select_evidence_with_report(
            reserve_authority_candidates(adaptive_pool(ranked, config), ranked, source_registry,
                authority_policy.ranking if authority_policy else config.authority_ranking, config,
                authority_policy.category_levels if authority_policy else None),
            config, parent_resolver=resolve_parent if parent_resolver else None,
            parent_ranker=rank_parent, aspects=aspects, source_registry=source_registry,
            authority_ranking=authority_policy.ranking if authority_policy else None,
            authority_categories=authority_policy.category_levels if authority_policy else None,
            token_budget=None if prompt_renderer else max(0, config.max_context_tokens
                - config.reserved_tokens_for_instructions - config.reserved_tokens_for_generation
                - count_tokens(request.original_query))))
        selected = selection.selected
        if observer:
            observer.summary("selection", selected=len(selected), expanded=len(selection.expanded),
                             documents=len({(e.chunk.document_id, e.chunk.document_version) for e in selected}),
                             warnings=len(selection.warnings))
        stage = "authority_conflicts"
        observed_nli = _ObservedNLI(nli, runtime) if nli else None
        authoritative, report = runtime.parallel((
            lambda: runtime.measure("authority", lambda: assess_authority(
                selected, config, registry=source_registry, as_of=as_of, policy=authority_policy,
                temporal_mode=temporal_mode)),
            lambda: runtime.measure("conflicts", lambda: analyze_evidence(
                _conflict_pool(ranked, (*selected, *selection.expanded)), config, scorer=conflict_scorer, nli=observed_nli,
                entity_resolver=entity_resolver, registry=source_registry,
                nli_compare_unmatched_subjects=nli_compare_unmatched_subjects)),
        ))
        if observer:
            observer.summary("authority", assessed=len(authoritative),
                             invalid=sum(e.provenance_state == "invalid" for e in authoritative),
                             registered=sum(e.registry_status == "registered" for e in authoritative),
                             temporal_failures=sum(e.recency in ("expired", "superseded", "not_yet_effective", "stale")
                                                   for e in authoritative))
            observer.summary("conflicts", comparisons=len(report.comparisons), skipped=report.comparisons_skipped,
                             unresolved=report.comparisons_unresolved, conflicts=len(report.conflicts))
        stage = "coverage"
        verifier = _ObservedSupport(support_verifier, runtime) if support_verifier else None

        def coverage_for(items):
            return assess_coverage(aspects, items, report=report, verifier=verifier, config=config)

        coverage = runtime.measure(stage, lambda: coverage_for(authoritative))
        if observer:
            observer.summary("coverage", mandatory=sum(a.mandatory for a in aspects),
                             supported=len(coverage.covered), partial=len(coverage.partial),
                             unresolved=len(coverage.missing), skipped=coverage.pairs_skipped)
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
            token_counter=counted, verification_token_counter=verification_token_counter,
            query=request.original_query, coverage=coverage, report=report,
            prompt_renderer=prompt_renderer, token_count_mode=(
                "approximate" if token_counter is count_tokens else
                "provided_tokenizer" if isinstance(token_counter, TokenizerCounter) else "provided")))
        if observer:
            observer.summary("context", budget=context.token_usage.get("budget", 0),
                             consumed=context.token_usage.get("context", 0), items=len(context.items),
                             compressed=sum(i.truncated for i in context.items), excluded=len(context.exclusions))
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

        report = report.model_copy(update={"gaps": (*report.gaps, *coverage_gaps(coverage))})
        stage = "packaging"
        warnings = (*request.upstream_warnings, *validated.warnings, *selection.warnings, *context.warnings)
        pool_truncated = len(ranked) < len(validated.accepted)
        if pool_truncated:
            warnings += ("reranking:conflict_pool_truncated",)
        if report.comparisons_skipped:
            warnings += (f"conflicts:comparisons_skipped:{report.comparisons_skipped}",)
        warnings += tuple(f"conflicts:{warning}" for warning in report.analysis_warnings)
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
            validation_completeness=validated.completeness,
            validation_rejections=dict(Counter(item.reason for item in validated.rejected)),
            original_query=request.original_query,
            rejected_evidence=tuple({"index": item.index, "chunk_id": item.chunk_id, "reason": item.reason}
                                    for item in validated.rejected[:1000]),
            require_temporal_validity=temporal_mode in ("current", "historical"),
            temporal_reference_missing=temporal_mode in ("current", "historical") and as_of is None,
            provenance_evidence=authoritative))
        if observer:
            observer.summary("packaging", status=package.evidence_status.value,
                             failed_gates=len(package.decision_details.get("hard_gate_failures", ())))
        return finish(package.model_copy(update={"decision_details": {
            **package.decision_details, "execution_metrics": runtime.metrics(),
            "selection_metrics": {"similarity_comparisons": selection.similarity_comparisons,
                                  "estimated_tokens": selection.estimated_tokens,
                                  "expanded_parents": len(selection.expanded)}}}))
    except Exception as exc:
        category = ("cancelled" if isinstance(exc, ExecutionCancelled) else
                    "deadline" if isinstance(exc, ExecutionDeadlineExceeded) else
                    "rate_limit" if isinstance(exc, ProviderLimitError) else
                    "timeout" if isinstance(exc, TimeoutError) else
                    "provider" if isinstance(exc, (TransientProviderError, ConnectionError)) else
                    "validation" if isinstance(exc, ValueError) and stage in ("input", "validation") else "internal")
        if observer:
            observer.emit("pipeline_error", stage, error_category=category)
        return finish(EvidencePackage(
            request_id=request.request_id, processing_status=ProcessingStatus.ERROR,
            error=ProcessingError(code={"cancelled": "execution_cancelled", "deadline": "deadline_exceeded"}.get(
                                      category, "assessment_failed"), message=str(exc) or type(exc).__name__,
                                  stage=stage),
            decision_details={"execution_metrics": runtime.metrics(), "error_category": category},
        ))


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


def assess_with_support_map(
    request: EvidenceInput,
    config: ComponentDConfig = ComponentDConfig(),
    *,
    assessment_id: str,
    support_attempt: int,
    bindings: dict[tuple[str, str, str], str] | None = None,
    required_terms_by_req: dict[str, tuple[str, ...]] | None = None,
    **assessment_options: Any,
):
    """Run ``assess()`` and return ``(AssessmentEnvelope, SupportMapSidecar | None)``.

    The sidecar is built only when ``processing_status == "ok"`` and
    ``evidence_status == "sufficient"`` using genuinely available metadata.
    Insufficient, conditionally sufficient, and error assessments return
    ``(envelope, None)``. Missing required sidecar metadata raises ``ValueError``
    rather than fabricating values.
    """
    from .integration_contract import AssessmentEnvelope, build_support_map

    package = assess(request, config, **assessment_options)
    envelope = AssessmentEnvelope(assessment_id=assessment_id, package=package)
    sidecar = build_support_map(
        envelope,
        attempt=support_attempt,
        question=request.original_query or None,
        bindings=bindings,
        required_terms_by_req=required_terms_by_req,
    )
    return envelope, sidecar
