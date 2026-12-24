import re
import time

from . import tracing
from .assembly import build_items
from .config import Config
from .errors import RetrievalError
from .fusion import fuse, merge_sub_queries
from .kb import KBBackendError
from .models import ErrorInfo, RetrievalRequest, RetrievalResultSet
from .planning import make_plan
from .query import classify, normalize
from .refinement import refine_plan
from .search import run_searches
from .security import build_filter
from .validation import validate

DEFAULT_CONFIG = Config()
_VERSION_RE = re.compile(r"^v([1-9][0-9]*)$")


def _version_key(ver: str) -> tuple:
    """Parses Component A's `v<int>` version strings numerically (`v10 > v2 > v1`)."""
    m = _VERSION_RE.match(ver or "")
    if m:
        return (1, int(m.group(1)), ver)
    return (0, 0, ver or "")


def _filter_latest_chunks(chunks: dict) -> dict:
    """Drops chunks marked `superseded` and older `document_version`s per `document_id`."""
    non_superseded = {
        cid: c
        for cid, c in chunks.items()
        if str(c.metadata.get("trust_level", "")).lower() != "superseded"
    }
    latest_by_doc: dict[str, tuple] = {}
    for c in non_superseded.values():
        key = _version_key(c.document_version)
        prev = latest_by_doc.get(c.document_id)
        if prev is None or key > prev:
            latest_by_doc[c.document_id] = key
    return {
        cid: c
        for cid, c in non_superseded.items()
        if _version_key(c.document_version) == latest_by_doc.get(c.document_id)
    }


def retrieve(request: RetrievalRequest, kb, config: Config = DEFAULT_CONFIG) -> RetrievalResultSet:
    """Entry point for Component C. Never raises: failures become status 'error'."""
    t0 = time.perf_counter()
    timings, counts = {}, {}
    profile = plan = filt = None
    strategy = "HYBRID"

    def lap(name, since):
        timings[name] = round((time.perf_counter() - since) * 1000, 2)
        return time.perf_counter()

    try:
        t = time.perf_counter()
        validate(request, config)
        query = normalize(request.query)
        profile = classify(query)
        plan = make_plan(query, profile, config)
        strategy = plan.strategy
        t = lap("understand_ms", t)

        ref = request.refinement
        if ref:
            plan, reason = refine_plan(plan, ref, query, request.budget, config)
            if plan is None:
                result = RetrievalResultSet(request.request_id, request.query, strategy.lower(), "exhausted", reason)
                return _done(request, profile, plan, filt, timings, counts, result, t0)

        filt = build_filter(request.identity)
        timeout_s = min(config.per_search_timeout_ms, request.budget.deadline_ms) / 1000
        lists, warnings = run_searches(kb, plan, filt, plan.top_k_per_list, timeout_s)
        t = lap("search_ms", t)

        per_sub = {sid: fuse(l.get("keyword"), l.get("vector"), config.rrf_k, plan.final_top_k) for sid, l in lists.items()}
        merged = merge_sub_queries(per_sub, request.budget.max_chunks)
        counts["fused"] = len(merged)

        if config.latest_version_only:
            t = lap("fuse_ms", t)
            all_chunks = kb.get_chunks([m.chunk_id for m in merged], filt)
            chunks = _filter_latest_chunks(all_chunks)
            merged = [m for m in merged if m.chunk_id in chunks]
            if ref:
                merged = [m for m in merged if m.chunk_id not in ref.seen_chunk_ids]
                if not merged:
                    result = RetrievalResultSet(request.request_id, request.query, strategy.lower(), "exhausted",
                                                "no_new_evidence", list(plan.warnings) + warnings)
                    return _done(request, profile, plan, filt, timings, counts, result, t0)
                chunks = {cid: c for cid, c in chunks.items() if cid in {m.chunk_id for m in merged}}
        else:
            if ref:
                merged = [m for m in merged if m.chunk_id not in ref.seen_chunk_ids]
                if not merged:
                    result = RetrievalResultSet(request.request_id, request.query, strategy.lower(), "exhausted",
                                                "no_new_evidence", list(plan.warnings) + warnings)
                    return _done(request, profile, plan, filt, timings, counts, result, t0)
            t = lap("fuse_ms", t)
            chunks = kb.get_chunks([m.chunk_id for m in merged], filt)

        parent_ids = [c.parent_id for c in chunks.values() if c.parent_id]
        visible_parents = set(kb.get_chunks(parent_ids, filt)) if parent_ids else set()
        items = build_items(merged, chunks, visible_parents)
        counts["returned"] = len(items)
        status = "completed" if items else "empty"
        result = RetrievalResultSet(request.request_id, request.query, strategy.lower(), status, None,
                                    list(plan.warnings) + warnings, items)
        lap("assemble_ms", t)
    except KBBackendError:
        result = RetrievalResultSet(request.request_id, request.query, strategy.lower(), "error", None, [], [],
                                    ErrorInfo("backend_failure", "Knowledge base chunk lookup failed.", True))
    except RetrievalError as e:
        result = RetrievalResultSet(request.request_id, request.query, strategy.lower(), "error", None, [], [],
                                    ErrorInfo(e.code, e.message, e.retryable))
    return _done(request, profile, plan, filt, timings, counts, result, t0)


def _done(request, profile, plan, filt, timings, counts, result, t0):
    timings["total_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    tracing.emit(request, profile, plan, filt, timings, counts, result)
    return result
