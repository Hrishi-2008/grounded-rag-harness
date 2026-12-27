"""Configuration for Component D.

All numeric thresholds, pool sizes, weights, and token limits are starting
placeholders — they are intentionally configurable and must be tuned against
project evaluation data and agreed upon with Components A, B, C, and E.

Using a frozen dataclass matches the convention in Components C and E:
once created, a config object cannot be accidentally mutated during a run.
To override a setting for a test or experiment, use ``dataclasses.replace``:

    from dataclasses import replace
    cfg = replace(ComponentDConfig(), selection_top_k=5)
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType


@dataclass(frozen=True)
class ComponentDConfig:
    """Centralized, immutable configuration for the eight-stage D pipeline."""

    # Stage 1 — Input Validation
    max_query_chars: int = 2000
    semantic_flag_threshold: float = 0.85
    max_similarity_pairs: int = 1000  # 0 disables pairwise similarity flagging
    max_candidate_count: int = 10000
    max_chunk_chars: int = 200000
    max_total_text_chars: int = 10000000
    max_metadata_nodes: int = 10000
    max_metadata_chars: int = 100000
    max_identity_chars: int = 512
    max_path_parts: int = 128
    max_sub_query_ids: int = 256

    # Stage 2 — Reranking
    rerank_pool_size: int = 20
    rerank_max_candidates: int = 10000
    rerank_evidence_reserve: int = 3
    upstream_fusion: str = "weighted"
    rrf_k: int = 60
    cross_encoder_max_length: int = 512
    rerank_max_candidates: int = 10000
    rerank_evidence_reserve: int = 3
    upstream_fusion: str = "weighted"  # weighted or rrf
    rrf_k: int = 60
    cross_encoder_max_length: int = 512
    score_fusion_alpha: float = 0.7  # weight given to reranker vs upstream signal
    use_llm_reranker: bool = False  # alternative path, not run after cross-encoder
    cross_encoder_model_path: str | None = None
    cross_encoder_device: str | None = None
    rank_signal_weight: float = 1.0
    vector_signal_weight: float = 0.0
    keyword_signal_weight: float = 0.0
    rerank_batch_size: int = 16
    adaptive_top_k: bool = True
    min_rerank_k: int = 3
    rerank_score_gap: float = 0.25
    allow_lexical_rerank_fallback: bool = False

    # Stage 3 — Evidence Selection
    min_relevance_threshold: float = 0.2
    selection_top_k: int = 8
    mmr_lambda: float = 0.7
    selection_coverage_weight: float = 0.25
    selection_source_diversity_weight: float = 0.15
    selection_version_weight: float = 0.05
    selection_authority_weight: float = 0.10
    selection_contrast_weight: float = 0.10
    selection_token_cost_weight: float = 0.03
    selection_authority_reserve: int = 3
    selection_candidate_budget: int = 10000
    selection_max_similarity_comparisons: int = 50000
    selection_max_parent_resolutions: int = 32
    selection_max_requirements: int = 64
    selection_adaptive_top_k: bool = True
    selection_min_k: int = 2
    selection_min_marginal_gain: float = 0.05
    enable_parent_expansion: bool = False

    # Stage 4 — Provenance and Authority
    # Example precedence order (lower number = higher authority). Must be agreed with team.
    # Stored as a read-only MappingProxyType in __post_init__ to prevent accidental mutation.
    authority_ranking: Mapping[str, int] = field(
        default_factory=lambda: {
            "approved": 1,
            "verified": 2,
            "internal": 3,
            "draft": 4,
            "unknown": 5,
        }
    )

    # Stage 5 — Contradiction and Gap Detection
    nli_confidence_threshold: float = 0.6
    max_claims_per_chunk: int = 20
    max_claim_comparisons: int = 500
    nli_failure_mode: str = "error"  # error or incomplete (rule fallback, never fully verified)

    # Stage 6 — Query Coverage
    mandatory_coverage_threshold: float = 0.8
    support_confidence_threshold: float = 0.8
    max_coverage_pairs: int = 500

    # Stage 7 — Context Engineering
    max_context_tokens: int = 4000
    reserved_tokens_for_instructions: int = 600
    reserved_tokens_for_generation: int = 800
    reserved_tokens_for_metadata: int = 0
    max_context_candidates: int = 1000
    enable_abstractive_compression: bool = False
    min_chunk_overlap_tokens: int = 3

    # Stage 8 — Sufficiency and Packaging
    sufficient_score_threshold: float = 0.75
    conditional_score_threshold: float = 0.45
    coverage_score_weight: float = 0.6
    relevance_score_weight: float = 0.4
    dimension_weights: Mapping[str, float] | None = None
    require_registered_sources: bool = True
    require_current_sources: bool = False
    require_authority_policy_reference: bool = False
    require_content_match: bool = False

    # Optimization layer (applied incrementally)
    enable_cache: bool = True
    cache_ttl_seconds: int = 300
    cache_max_entries: int = 1024
    enable_parallel_processing: bool = True
    max_parallel_workers: int = 4
    max_retries: int = 2
    retry_backoff_seconds: float = 0.05
    provider_slot_timeout_seconds: float = 30.0
    enable_observability: bool = False
    observability_log_level: str = "INFO"
    trace_max_events: int = 256
    max_requests_per_second: float = 0.0
    provider_rate_limits: Mapping[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Validate configuration invariants and freeze mutable mappings."""
        integer_fields = (
            "selection_candidate_budget", "selection_max_similarity_comparisons",
            "selection_authority_reserve",
            "selection_max_parent_resolutions", "selection_max_requirements", "selection_min_k",
            "rerank_max_candidates", "rerank_evidence_reserve", "rrf_k", "cross_encoder_max_length",
            "max_query_chars", "max_similarity_pairs", "rerank_pool_size",
            "rerank_max_candidates", "rerank_evidence_reserve", "rrf_k", "cross_encoder_max_length",
            "max_candidate_count", "max_chunk_chars", "max_total_text_chars",
            "max_metadata_nodes", "max_metadata_chars", "max_identity_chars",
            "max_path_parts", "max_sub_query_ids",
            "rerank_batch_size", "min_rerank_k", "selection_top_k",
            "max_claims_per_chunk", "max_claim_comparisons", "max_coverage_pairs",
            "max_context_tokens", "reserved_tokens_for_instructions",
            "reserved_tokens_for_generation", "min_chunk_overlap_tokens",
            "cache_ttl_seconds", "cache_max_entries", "max_parallel_workers", "max_retries",
        )
        for name in integer_fields:
            if type(getattr(self, name)) is not int:
                raise ValueError(f"{name} must be an integer")
        for name in ("max_candidate_count", "max_chunk_chars", "max_total_text_chars",
                     "max_metadata_nodes", "max_metadata_chars", "max_identity_chars",
                     "max_path_parts", "max_sub_query_ids"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")
        if self.max_query_chars <= 0:
            raise ValueError("max_query_chars must be > 0")
        if type(self.max_similarity_pairs) is not int or self.max_similarity_pairs < 0:
            raise ValueError("max_similarity_pairs must be a non-negative integer")
        if self.rerank_pool_size <= 0:
            raise ValueError("rerank_pool_size must be > 0")
        if self.rerank_max_candidates <= 0 or self.rrf_k <= 0 or self.cross_encoder_max_length <= 0:
            raise ValueError("Reranking candidate, RRF and model length limits must be positive")
        if not 0 <= self.rerank_evidence_reserve <= 32 or self.upstream_fusion not in ("weighted", "rrf"):
            raise ValueError("Invalid reranking reserve or upstream fusion")
        if self.rerank_max_candidates <= 0 or self.cross_encoder_max_length <= 0 or self.rrf_k <= 0:
            raise ValueError("Reranking candidate, model length and RRF limits must be positive")
        if self.rerank_evidence_reserve < 0 or self.upstream_fusion not in ("weighted", "rrf"):
            raise ValueError("Invalid reranking reserve or upstream_fusion")
        if self.rerank_batch_size <= 0 or self.min_rerank_k <= 0:
            raise ValueError("rerank_batch_size and min_rerank_k must be > 0")
        weights = (self.rank_signal_weight, self.vector_signal_weight, self.keyword_signal_weight)
        if any(not 0 <= weight <= 1 for weight in weights) or sum(weights) <= 0:
            raise ValueError("Retrieval signal weights must be in [0, 1] with a positive sum")
        if self.selection_top_k <= 0:
            raise ValueError("selection_top_k must be > 0")
        if self.selection_top_k > 128 or self.selection_min_k <= 0 or self.selection_max_requirements <= 0:
            raise ValueError("Selection top-k must be at most 128 and minimum limits positive")
        if min(self.selection_candidate_budget, self.selection_max_similarity_comparisons, self.selection_authority_reserve,
               self.selection_max_parent_resolutions) < 0:
            raise ValueError("Selection budgets must be non-negative")
        if (self.selection_authority_weight > 0.2 or self.selection_contrast_weight > 0.2
                or self.selection_token_cost_weight > 0.1 or self.selection_authority_reserve > 32):
            raise ValueError("Selection authority/contrast weights or reserve exceed limits")
        if self.nli_failure_mode not in ("error", "incomplete"):
            raise ValueError("nli_failure_mode must be error or incomplete")
        if self.max_claims_per_chunk <= 0 or self.max_claim_comparisons < 0:
            raise ValueError("Claim limits must be positive, with comparisons >= 0")
        if self.max_coverage_pairs < 0:
            raise ValueError("max_coverage_pairs must be >= 0")
        if self.reserved_tokens_for_instructions < 0:
            raise ValueError("reserved_tokens_for_instructions must be >= 0")
        if self.reserved_tokens_for_generation < 0:
            raise ValueError("reserved_tokens_for_generation must be >= 0")
        if type(self.reserved_tokens_for_metadata) is not int or self.reserved_tokens_for_metadata < 0:
            raise ValueError("reserved_tokens_for_metadata must be a non-negative integer")
        if type(self.max_context_candidates) is not int or self.max_context_candidates <= 0:
            raise ValueError("max_context_candidates must be a positive integer")
        if self.max_context_tokens <= (
            self.reserved_tokens_for_instructions + self.reserved_tokens_for_generation + self.reserved_tokens_for_metadata
        ):
            raise ValueError(
                "max_context_tokens must exceed combined instruction and generation reserves"
            )
        if self.min_chunk_overlap_tokens <= 0:
            raise ValueError("min_chunk_overlap_tokens must be positive")

        unit_interval_fields = {
            "semantic_flag_threshold": self.semantic_flag_threshold,
            "score_fusion_alpha": self.score_fusion_alpha,
            "rerank_score_gap": self.rerank_score_gap,
            "min_relevance_threshold": self.min_relevance_threshold,
            "mmr_lambda": self.mmr_lambda,
            "selection_coverage_weight": self.selection_coverage_weight,
            "selection_source_diversity_weight": self.selection_source_diversity_weight,
            "selection_version_weight": self.selection_version_weight,
            "selection_authority_weight": self.selection_authority_weight,
            "selection_contrast_weight": self.selection_contrast_weight,
            "selection_token_cost_weight": self.selection_token_cost_weight,
            "selection_min_marginal_gain": self.selection_min_marginal_gain,
            "nli_confidence_threshold": self.nli_confidence_threshold,
            "mandatory_coverage_threshold": self.mandatory_coverage_threshold,
            "support_confidence_threshold": self.support_confidence_threshold,
        }
        for name, value in unit_interval_fields.items():
            if not 0.0 <= value <= 1.0:
                raise ValueError(f"{name} must be between 0.0 and 1.0")

        if not 0.0 <= self.conditional_score_threshold <= self.sufficient_score_threshold <= 1.0:
            raise ValueError(
                "Score thresholds must satisfy 0 <= conditional <= sufficient <= 1"
            )
        if (not 0 <= self.coverage_score_weight <= 1 or not 0 <= self.relevance_score_weight <= 1
                or self.coverage_score_weight + self.relevance_score_weight <= 0):
            raise ValueError("Decision weights must be in [0, 1] with a positive sum")
        if self.dimension_weights is not None:
            names = {"coverage", "relevance", "conflicts", "provenance", "temporal", "integrity",
                     "analysis", "context", "dependencies"}
            weights = dict(self.dimension_weights)
            if (not weights or set(weights) - names or any(type(v) not in (int, float) or not 0 <= v <= 1
                    for v in weights.values()) or sum(weights.values()) <= 0):
                raise ValueError("Invalid dimension weights")
            object.__setattr__(self, "dimension_weights", MappingProxyType(weights))
        if self.cache_ttl_seconds < 0:
            raise ValueError("cache_ttl_seconds must be >= 0")
        if self.cache_max_entries <= 0:
            raise ValueError("cache_max_entries must be > 0")
        if not 0 <= self.retry_backoff_seconds <= 60:
            raise ValueError("retry_backoff_seconds must be between 0 and 60")
        if type(self.provider_slot_timeout_seconds) not in (int, float) or not 0 < self.provider_slot_timeout_seconds <= 3600:
            raise ValueError("provider_slot_timeout_seconds must be in (0, 3600]")
        if type(self.enable_observability) is not bool or self.observability_log_level not in ("DEBUG", "INFO", "WARNING", "ERROR"):
            raise ValueError("Invalid observability configuration")
        if type(self.trace_max_events) is not int or not 1 <= self.trace_max_events <= 10000:
            raise ValueError("trace_max_events must be in [1, 10000]")
        if not 0 <= self.max_requests_per_second <= 100000:
            raise ValueError("max_requests_per_second must be between 0 and 100000")
        if any(not isinstance(k, str) or not k or not 0 < v <= 100000
               for k, v in self.provider_rate_limits.items()):
            raise ValueError("Provider rate limits must have names and positive rates")
        object.__setattr__(self, "provider_rate_limits", MappingProxyType(dict(self.provider_rate_limits)))
        if self.max_retries < 0:
            raise ValueError("max_retries must be >= 0")
        if self.max_parallel_workers <= 0:
            raise ValueError("max_parallel_workers must be > 0")

        # Wrap authority_ranking in a read-only proxy so callers cannot mutate
        # keys inside a supposedly frozen config object.
        object.__setattr__(
            self, "authority_ranking", MappingProxyType(dict(self.authority_ranking))
        )
