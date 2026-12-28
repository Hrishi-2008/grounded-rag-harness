from dataclasses import replace
from typing import Optional

from .config import Config
from .models import Budget, Refinement, RetrievalPlan, SubQuery
from .query import key_terms


def refine_plan(plan: RetrievalPlan, ref: Refinement, query: str, budget: Budget, config: Config):
    """Returns (new_plan, None) or (None, reason). C keeps no state: E sends attempt and seen ids."""
    if budget.deadline_ms < config.min_refinement_ms:
        return None, "deadline"
    if ref.attempt > config.max_refinement_attempts:
        return None, "attempt_limit"
    if ref.attempt == 1:                                   # rung 1: widen
        return replace(plan, top_k_per_list=min(plan.top_k_per_list * 2, config.top_k_cap)), None
    if ref.attempt == 2:                                   # rung 2: reformulate around the gaps
        terms = " ".join(key_terms(query))
        subs = tuple(SubQuery(f"r{i + 1}", f"{item} {terms}".strip())
                     for i, item in enumerate(ref.missing_information))
        if not subs:
            return plan, None
        return replace(plan, sub_queries=subs[: config.max_sub_queries]), None
    return None, "rung_unavailable"                        # rung 3 (tree search) is not built
