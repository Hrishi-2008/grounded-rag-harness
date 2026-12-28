from dataclasses import replace

from .config import Config
from .models import QueryProfile, RetrievalPlan, SubQuery
from .query import ID_RE


def make_plan(query: str, profile: QueryProfile, config: Config) -> RetrievalPlan:
    warnings = []
    if profile.type == "COMPARISON":
        texts = list(profile.parts) + [query]
    elif profile.type == "MULTI_PART":
        texts = list(profile.parts)
    else:
        texts = [query]
    if len(texts) > config.max_sub_queries:
        texts = texts[: config.max_sub_queries]
        warnings.append("parts_truncated")
    strategy = "KEYWORD" if ID_RE.fullmatch(query) else "HYBRID"
    subs = tuple(SubQuery(f"q{i + 1}", t) for i, t in enumerate(texts))
    return RetrievalPlan(strategy, subs, config.top_k_per_list, config.final_top_k, tuple(warnings))


__all__ = ["make_plan", "replace"]
