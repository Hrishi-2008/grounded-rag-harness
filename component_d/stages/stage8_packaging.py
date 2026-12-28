"""Apply evidence hard gates and package an auditable decision."""
from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Sequence

from ..config import ComponentDConfig
from ..contracts import EvidencePackage, EvidenceStatus, ProcessingStatus
from .evidence_models import AuthorityEvidence, Conflict, ConflictReport, Coverage, PackedContext
from .stage1_validation import ValidationCompleteness

ScoreCalibrator = Callable[[float], float]


def decide_status(score: float, gates: Sequence[str], eligible_for_sufficient: bool,
                  config: ComponentDConfig) -> EvidenceStatus:
    """Apply the same ordered decision rules in packaging and offline evaluation."""
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score) or not 0 <= score <= 1:
        raise ValueError("Decision score must be a finite number in [0, 1]")
    if gates or score < config.conditional_score_threshold:
        return EvidenceStatus.INSUFFICIENT
    if score >= config.sufficient_score_threshold and eligible_for_sufficient:
        return EvidenceStatus.SUFFICIENT
    return EvidenceStatus.CONDITIONALLY_SUFFICIENT


def package_evidence(
    request_id: str,
    evidence: Sequence[AuthorityEvidence],
    coverage: Coverage,
    conflicts: Sequence[Conflict],
    context: PackedContext,
    config: ComponentDConfig = ComponentDConfig(),
    *,
    warnings: tuple[str, ...] = (),
    report: ConflictReport | None = None,
    calibrator: ScoreCalibrator | None = None,
    pool_truncated: bool = False,
    provenance_evidence: Sequence[AuthorityEvidence] | None = None,
    validation_completeness: ValidationCompleteness = ValidationCompleteness.COMPLETE,
    validation_rejections: dict[str, int] | None = None,
    require_temporal_validity: bool = False,
    temporal_reference_missing: bool = False,
    original_query: str | None = None,
    rejected_evidence: Sequence[dict] = (),
) -> EvidencePackage:
    """Score evidence while keeping mandatory and conflict gates authoritative."""
    if report is not None and tuple(conflicts) != report.conflicts:
        raise ValueError("Conflict list must match the complete conflict report")
    identities = {(e.ranked.chunk.document_id, e.ranked.chunk.document_version,
                   e.ranked.chunk.chunk_id) for e in evidence}
    if any((i.citation.document_id, i.citation.document_version, i.citation.chunk_id)
           not in identities for i in context.items):
        raise ValueError("Context citation has no corresponding evidence")
    rendered = "\n\n".join(f"[{n}] {item.citation.document_id} v{item.citation.document_version}\n{item.text}"
                             for n, item in enumerate(context.items, 1))
    if rendered != context.text:
        raise ValueError("Context text does not match its citation items")
    if context.token_usage.get("context", 0) > context.token_usage.get("budget", 0):
        raise ValueError("Context exceeds its token budget")
    if ("prompt" in context.token_usage and context.token_usage["prompt"] + context.token_usage.get("generation", 0)
            > context.token_usage["budget"] + context.token_usage.get("generation", 0)):
        raise ValueError("Rendered prompt exceeds its token budget")
    delivered = {(i.citation.document_id, i.citation.document_version, i.citation.chunk_id): i.text
                 for i in context.items}
    delivered_support = {cell.requirement_id for cell in coverage.matrix
                         if cell.status == "supported" and cell.quote and
                         cell.quote in delivered.get((cell.document_id, cell.document_version, cell.chunk_id), "")}
    delivered_evidence = [e for e in evidence if
        (e.ranked.chunk.document_id, e.ranked.chunk.document_version, e.ranked.chunk.chunk_id) in delivered]
    relevance = (sum(e.ranked.relevance for e in delivered_evidence) / len(delivered_evidence)
                 if delivered_evidence else 0.0)
    weight = config.coverage_score_weight + config.relevance_score_weight
    raw_score = ((config.coverage_score_weight * coverage.weighted_ratio
                  + config.relevance_score_weight * relevance) / weight) if context.items else 0.0
    gates = []
    mandatory = {a.id for a in coverage.requirements if a.mandatory}
    missing_mandatory = mandatory - (set(coverage.covered) & delivered_support)
    if not context.items or not (set(coverage.covered) & delivered_support):
        gates.append("no_supported_evidence")
    if missing_mandatory:
        gates.append("missing_mandatory_requirements")
    if any(c.material for c in conflicts):
        gates.append("material_conflict")
    invalid_times = {"expired", "not_yet_effective", "stale", "future_published", "superseded"}
    invalid_time_ids = {(e.ranked.chunk.document_id, e.ranked.chunk.document_version, e.ranked.chunk.chunk_id)
                        for e in delivered_evidence if e.recency in invalid_times}
    invalid_time_support = {c.requirement_id for c in coverage.matrix if c.status == "supported"
                            and (c.document_id, c.document_version, c.chunk_id) in invalid_time_ids
                            and c.quote and c.quote in delivered.get((c.document_id, c.document_version, c.chunk_id), "")}
    valid_time_support = {c.requirement_id for c in coverage.matrix if c.status == "supported"
                          and (c.document_id, c.document_version, c.chunk_id) not in invalid_time_ids
                          and c.quote and c.quote in delivered.get((c.document_id, c.document_version, c.chunk_id), "")}
    if mandatory.intersection(invalid_time_support - valid_time_support):
        gates.append("invalid_temporal_evidence")
    if any(e.provenance_state == "invalid" or e.content_verification == "mismatch" or e.identity_mismatch
           for e in delivered_evidence):
        gates.append("provenance_integrity_failure")
    if (config.require_registered_sources or config.require_current_sources or require_temporal_validity
            or config.require_content_match or config.require_authority_policy_reference
            or any(e.recency in ("expired", "not_yet_effective", "stale", "future_published", "superseded")
                   for e in delivered_evidence)):
        eligible = {(e.ranked.chunk.document_id, e.ranked.chunk.document_version, e.ranked.chunk.chunk_id)
                    for e in delivered_evidence
                    if (not config.require_registered_sources or
                        (e.registry_status == "registered" and e.level != "unknown"))
                    and e.recency not in ("expired", "not_yet_effective", "stale", "future_published", "superseded")
                    and e.content_verification != "mismatch" and not e.identity_mismatch and e.provenance_state != "invalid"
                    and (not config.require_content_match or e.content_verification == "matched")
                    and (not config.require_authority_policy_reference or e.policy_status == "referenced")
                    and (not (config.require_current_sources or require_temporal_validity) or e.recency == "current")}
        supported_eligible = {cell.requirement_id for cell in coverage.matrix
                              if cell.status == "supported" and cell.quote and
                              cell.quote in delivered.get((cell.document_id, cell.document_version, cell.chunk_id), "") and
                              (cell.document_id, cell.document_version, cell.chunk_id) in eligible}
        if mandatory - supported_eligible or (not mandatory and not supported_eligible):
            gates.append("source_requirements_unmet")
    incomplete_reasons = []
    if temporal_reference_missing:
        incomplete_reasons.append("temporal_reference_missing")
    if validation_completeness is ValidationCompleteness.INCOMPLETE:
        incomplete_reasons.append("validation_rejected_evidence")
    if report is None:
        incomplete_reasons.append("conflict_report_missing")
    if pool_truncated:
        incomplete_reasons.append("ranked_pool_truncated")
    mandatory_pairs_skipped = bool(coverage.pairs_skipped and (
        not coverage.skipped_by_requirement or mandatory.intersection(coverage.skipped_by_requirement)))
    if mandatory_pairs_skipped:
        incomplete_reasons.append("coverage_pairs_skipped")
    if mandatory.intersection(coverage.unresolved_dependencies):
        incomplete_reasons.append("coverage_dependencies_unresolved")
    if report and report.comparisons_skipped:
        incomplete_reasons.append("conflict_comparisons_skipped")
    if report and report.comparisons_unresolved:
        incomplete_reasons.append("conflict_comparisons_unresolved")
    if report and any(g.reason == "claim_limit_reached" for g in report.gaps):
        incomplete_reasons.append("claim_limit_reached")
    # Known budget/dependency failures are blocking. A missing report or
    # rejected record remains qualified for compatibility with existing clients.
    blocking_analysis = {"coverage_pairs_skipped", "coverage_dependencies_unresolved",
                         "conflict_comparisons_skipped", "conflict_comparisons_unresolved",
                         "claim_limit_reached", "ranked_pool_truncated"}
    if blocking_analysis.intersection(incomplete_reasons):
        gates.append("incomplete_mandatory_analysis")
    if missing_mandatory and context.exclusions:
        gates.append("critical_context_excluded")
    dimensions = {
        "coverage": coverage.mandatory_ratio if not missing_mandatory else 0.0,
        "relevance": relevance,
        "conflicts": float(not any(c.material for c in conflicts)),
        "provenance": float("source_requirements_unmet" not in gates),
        "temporal": float(not temporal_reference_missing and all(
            e.recency == "current" if require_temporal_validity or config.require_current_sources else
            e.recency not in ("expired", "not_yet_effective", "stale", "future_published", "superseded")
            for e in delivered_evidence)),
        "integrity": float("provenance_integrity_failure" not in gates),
        "analysis": float(not incomplete_reasons),
        "context": float(bool(context.items) and not missing_mandatory and not any(i.truncated for i in context.items)),
        "dependencies": float(not mandatory.intersection(coverage.unresolved_dependencies)),
    }
    if config.dimension_weights:
        raw_score = sum(dimensions[k] * w for k, w in config.dimension_weights.items()) / sum(config.dimension_weights.values())
    score = calibrator(raw_score) if calibrator else raw_score
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 1 or not math.isfinite(score):
        raise ValueError("Calibrator must return a finite score between 0 and 1")
    eligible_for_sufficient = (not incomplete_reasons and report is not None and coverage.mandatory_ratio >= config.mandatory_coverage_threshold
          and not any(c.material for c in conflicts) and not missing_mandatory and not mandatory_pairs_skipped and not pool_truncated
          and (set(coverage.covered) & mandatory) <= delivered_support
           and not (report and (report.comparisons_skipped or report.comparisons_unresolved or
                               any(g.reason == "claim_limit_reached" for g in report.gaps)))
          and not any(item.truncated for item in context.items))
    status = decide_status(score, gates, eligible_for_sufficient, config)
    reason = (", ".join(gates) if gates else "score below conditional threshold"
              if status is EvidenceStatus.INSUFFICIENT else "all gates passed"
              if status is EvidenceStatus.SUFFICIENT else "evidence requires qualification" +
              (": " + ", ".join(incomplete_reasons) if incomplete_reasons else ""))
    provenance = [
        {"document_id": e.ranked.chunk.document_id, "document_version": e.ranked.chunk.document_version,
         "chunk_id": e.ranked.chunk.chunk_id, "authority_level": e.level,
         "registry_status": e.registry_status, "recency": e.recency,
         "declared_level": e.declared_level, "policy_id": e.policy_id, "policy_status": e.policy_status,
         "content_verification": e.content_verification, "source_details": e.source_details,
         "provenance_state": e.provenance_state,
         "identity_mismatch": e.identity_mismatch,
         "source_provenance": e.ranked.chunk.provenance, "source_metadata": e.ranked.chunk.metadata,
         "warnings": e.authority_warnings,
         "rendered": (e.ranked.chunk.document_id, e.ranked.chunk.document_version,
                      e.ranked.chunk.chunk_id) in delivered}
        for e in (provenance_evidence if provenance_evidence is not None else evidence)
    ]
    details = {"hard_gate_failures": gates, "missing_mandatory": sorted(missing_mandatory),
               "original_query": original_query,
               "dimension_scores": dimensions, "score_kind": "heuristic",
               "dimension_weights": dict(config.dimension_weights) if config.dimension_weights else None,
               "supported_mandatory": sorted(mandatory - missing_mandatory),
               "unresolved_dependencies": coverage.unresolved_dependencies,
               "contradicted_requirements": coverage.contradicted,
               "rejected_evidence": tuple(rejected_evidence[:1000]),
               "rejected_evidence_count": sum((validation_rejections or {}).values()),
               "hard_gate_results": {name: name not in gates for name in (
                   "no_supported_evidence", "missing_mandatory_requirements", "material_conflict",
                   "provenance_integrity_failure", "source_requirements_unmet", "invalid_temporal_evidence",
                   "incomplete_mandatory_analysis", "critical_context_excluded")},
               "additional_evidence_needed": sorted(missing_mandatory),
               "decision_limitations": tuple(dict.fromkeys((*gates, *incomplete_reasons,
                   *(("context_truncated",) if any(i.truncated for i in context.items) else ())))),
               "raw_score": raw_score, "calibrator_applied": calibrator is not None,
               "calibrated": False, "calibration_validation": "not_verified",
               "score_components": {"coverage": coverage.weighted_ratio, "relevance": relevance,
                                    "coverage_weight": config.coverage_score_weight,
                                    "relevance_weight": config.relevance_score_weight},
               "decision_thresholds": {"conditional": config.conditional_score_threshold,
                                       "sufficient": config.sufficient_score_threshold,
                                       "mandatory_coverage": config.mandatory_coverage_threshold},
               "calibration_id": getattr(calibrator, "calibration_id", "external_callable_unidentified")
                                 if calibrator else "identity",
               "token_count_mode": context.token_count_mode, "prompt_count_mode": context.prompt_count_mode,
                 "context_exclusions": context.exclusions,
                 "context_trace": [{"citation": i.citation.model_dump(), "reason": i.inclusion_reason,
                                    "compression": i.compression, "source_offsets": i.source_offsets}
                                   for i in context.items],
               "analysis_incomplete": bool(incomplete_reasons),
               "incomplete_reasons": incomplete_reasons,
               "validation_completeness": validation_completeness.value,
               "validation_rejections": validation_rejections or {},
               "ranked_pool_truncated": pool_truncated,
               "evidence_gaps": [g.model_dump() for g in report.gaps] if report else [],
                 "conflict_analysis": {
                     "comparisons_performed": len(report.comparisons),
                     "comparisons_skipped": report.comparisons_skipped,
                     "comparisons_unresolved": report.comparisons_unresolved,
                     "skip_reasons": {"comparison_budget": report.comparisons_skipped}
                         if report.comparisons_skipped else {},
                     "methods": dict(Counter(c.method for c in report.comparisons)),
                     "warnings": report.analysis_warnings,
                 } if report else None,
               "claim_comparisons": [c.model_dump() for c in report.comparisons] if report else []}
    return EvidencePackage(
        request_id=request_id, processing_status=ProcessingStatus.OK, evidence_status=status,
        packed_context=context.text, citations=tuple(item.citation for item in context.items),
        missing_information=coverage.missing, conflicts=tuple(c.model_dump() for c in conflicts),
        coverage_summary=coverage.model_dump(), provenance_summary={"sources": provenance},
        token_usage=context.token_usage, warnings=warnings, overall_score=score,
        assessment_reason=reason, decision_details=details,
    )
