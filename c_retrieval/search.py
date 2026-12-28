from concurrent.futures import ThreadPoolExecutor, wait

from .errors import RetrievalError
from .models import AccessFilter, RetrievalPlan


def run_searches(kb, plan: RetrievalPlan, filt: AccessFilter, top_k: int, timeout_s: float):
    """Runs every (sub-query, search kind) in parallel. Returns (lists, warnings).
    lists[sub_query_id] = {"keyword": [...], "vector": [...]} (a kind is absent if it failed)."""
    kinds = ["keyword"] if plan.strategy == "KEYWORD" else ["keyword", "vector"]
    pool = ThreadPoolExecutor(max_workers=8)
    jobs = {}
    for sq in plan.sub_queries:
        for kind in kinds:
            fn = kb.keyword_search if kind == "keyword" else kb.vector_search
            jobs[pool.submit(fn, sq.text, filt, top_k)] = (sq.id, kind)
    done, not_done = wait(jobs, timeout=timeout_s)
    pool.shutdown(wait=False, cancel_futures=True)   # a hung call cannot be killed; we stop waiting for it

    lists = {sq.id: {} for sq in plan.sub_queries}
    failed = {k: 0 for k in kinds}
    last_err = None
    for fut in done:
        sid, kind = jobs[fut]
        exc = fut.exception()
        if exc is None:
            lists[sid][kind] = fut.result()
        else:
            failed[kind] += 1
            last_err = exc
    for fut in not_done:
        failed[jobs[fut][1]] += 1

    per_kind = len(plan.sub_queries)
    dead = [k for k in kinds if failed[k] >= per_kind]
    warnings = []
    if len(dead) == len(kinds):
        if not_done:
            raise RetrievalError("backend_timeout", "Search backend timed out.", True)
        if last_err is not None and hasattr(last_err, "code") and hasattr(last_err, "retryable"):
            raise RetrievalError(str(last_err.code), str(last_err) or "Search backend failed.", bool(last_err.retryable))
        raise RetrievalError("backend_failure", "Search backend failed.", True)
    for k in dead:
        warnings.append("degraded:vector_only" if k == "keyword" else "degraded:keyword_only")
    if not dead and any(failed.values()):
        warnings.append("degraded:partial")
    return lists, warnings
