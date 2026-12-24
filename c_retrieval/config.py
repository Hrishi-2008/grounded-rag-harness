from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    """Starting values. Tune them in Phase 5 using the shared test set."""
    query_max_chars: int = 2000
    max_sub_queries: int = 4
    top_k_per_list: int = 30
    top_k_cap: int = 100
    rrf_k: int = 60
    final_top_k: int = 30
    per_search_timeout_ms: int = 800
    max_refinement_attempts: int = 2
    min_refinement_ms: int = 200
    llm_fallback: bool = False
    tree_search: bool = False
    latest_version_only: bool = False
