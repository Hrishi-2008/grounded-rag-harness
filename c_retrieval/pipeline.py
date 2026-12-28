import re
import time
from dataclasses import replace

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
from .security import build_filter, permission_scope_hash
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


def _check_deadline(started_at: float, deadline_ms: int) -> int:
    remaining = deadline_ms - int((time.perf_counter() - started_at) * 1000)
    if remaining <= 0:
        raise RetrievalError("backend_timeout", "Search deadline exceeded.", True)
    return remaining


def _validate_version_consistency(merged: list, chunks: dict, warnings: list) -> tuple[dict, int]:
    """C-R01: Drop fetched chunks whose document_id/version/generation changed since search."""
    consistent: dict = {}
    mismatched = 0
    for m in merged:
        c = chunks.get(m.chunk_id)
        if c is None:
            continue
        hit = m.hit
        if (
            (hit.document_id is not None and c.document_id != hit.document_id)
            or (hit.document_version is not None and c.document_version != hit.document_version)
            or (hit.generation_id is not None and c.generation_id != hit.generation_id)
        ):
            mismatched += 1
            warnings.append(f"version_mismatch:{m.chunk_id}")
            continue
        consistent[m.chunk_id] = c
    return consistent, mismatched


def retrieve(request: RetrievalRequest, kb, config: Config = DEFAULT_CONFIG) -> RetrievalResultSet:
    """Entry point for Component C. Never raises: failures become status 'error'."""
    t0 = time.perf_counter()
    timings, counts = {}, {}
    profile = plan = filt = None
    strategy = "HYBRID"
    scope_hash = None
    attempt = request.refinement.attempt if request.refinement else 0

    def lap(name, since):
        timings[name] = round((time.perf_counter() - since) * 1000, 2)
        return time.perf_counter()

    def wrap(result: RetrievalResultSet) -> RetrievalResultSet:
        result.trace_id = request.trace_id
        result.permission_scope_hash = scope_hash
        result.attempt = attempt
        return _done(request, profile, plan, filt, timings, counts, result, t0)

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
                return wrap(
                    RetrievalResultSet(
                        request.request_id, request.query, strategy.lower(), "exhausted", reason
                    )
                )

        filt = replace(
            build_filter(request.identity),
            request_id=request.request_id,
            trace_id=request.trace_id,
            deadline_ms=request.budget.deadline_ms,
            started_at=t0,
        )
        scope_hash = permission_scope_hash(filt)
        remaining_ms = _check_deadline(t0, request.budget.deadline_ms)
        timeout_s = min(config.per_search_timeout_ms, remaining_ms) / 1000
        lists, warnings = run_searches(kb, plan, filt, plan.top_k_per_list, timeout_s)
        t = lap("search_ms", t)

        per_sub = {
            sid: fuse(l.get("keyword"), l.get("vector"), config.rrf_k, plan.final_top_k)
            for sid, l in lists.items()
        }
        merged = merge_sub_queries(per_sub, request.budget.max_chunks)
        counts["fused"] = len(merged)

        all_warnings = list(plan.warnings) + warnings
        mismatched = 0
        if config.latest_version_only:
            t = lap("fuse_ms", t)
            if merged:
                _check_deadline(t0, request.budget.deadline_ms)
                raw_chunks = kb.get_chunks([m.chunk_id for m in merged], filt)
                checked, mismatched = _validate_version_consistency(merged, raw_chunks, all_warnings)
                chunks = _filter_latest_chunks(checked)
            else:
                chunks = {}
            merged = [m for m in merged if m.chunk_id in chunks]
            if ref:
                merged = [m for m in merged if m.chunk_id not in ref.seen_chunk_ids]
                if not merged:
                    return wrap(
                        RetrievalResultSet(
                            request.request_id,
                            request.query,
                            strategy.lower(),
                            "exhausted",
                            "no_new_evidence",
                            all_warnings,
                        )
                    )
                chunks = {cid: c for cid, c in chunks.items() if cid in {m.chunk_id for m in merged}}
        else:
            if ref:
                merged = [m for m in merged if m.chunk_id not in ref.seen_chunk_ids]
                if not merged:
                    return wrap(
                        RetrievalResultSet(
                            request.request_id,
                            request.query,
                            strategy.lower(),
                            "exhausted",
                            "no_new_evidence",
                            all_warnings,
                        )
                    )
            t = lap("fuse_ms", t)
            if merged:
                _check_deadline(t0, request.budget.deadline_ms)
                raw_chunks = kb.get_chunks([m.chunk_id for m in merged], filt)
                chunks, mismatched = _validate_version_consistency(merged, raw_chunks, all_warnings)
            else:
                chunks = {}

        parent_ids = [c.parent_id for c in chunks.values() if c.parent_id]
        if parent_ids:
            _check_deadline(t0, request.budget.deadline_ms)
            if hasattr(kb, "visible_parent_ids"):
                visible_parents = kb.visible_parent_ids(chunks, filt)
            else:
                unique_parents = list(dict.fromkeys(parent_ids))
                visible_parents = set(kb.get_chunks(unique_parents, filt))
        else:
            visible_parents = set()

        items = build_items(merged, chunks, visible_parents)
        counts["returned"] = len(items)

        # C-R02: Distinguish genuine empty search from missing/vanished fetched evidence.
        expected_count = len(merged)
        missing_count = expected_count - len(items)
        status_reason = None
        if items:
            status = "completed"
            if missing_count > 0:
                all_warnings.append(f"fetch_partial:{missing_count}")
        elif expected_count > 0:
            status = "empty"
            status_reason = (
                "version_mismatch"
                if mismatched == expected_count
                else "fetched_evidence_missing"
            )
            all_warnings.append("fetch_missing_all")
        else:
            status = "empty"

        result = RetrievalResultSet(
            request.request_id,
            request.query,
            strategy.lower(),
            status,
            status_reason,
            all_warnings,
            items,
        )
        lap("assemble_ms", t)
    except KBBackendError as e:
        code = getattr(e, "code", "backend_failure") or "backend_failure"
        retryable = bool(getattr(e, "retryable", True))
        msg = str(e) or "Knowledge base chunk lookup failed."
        result = RetrievalResultSet(
            request.request_id,
            request.query,
            strategy.lower(),
            "error",
            None,
            [],
            [],
            ErrorInfo(code, msg, retryable),
        )
    except RetrievalError as e:
        result = RetrievalResultSet(
            request.request_id,
            request.query,
            strategy.lower(),
            "error",
            None,
            [],
            [],
            ErrorInfo(e.code, e.message, e.retryable),
        )
    return wrap(result)


def _done(request, profile, plan, filt, timings, counts, result, t0):
    timings["total_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    tracing.emit(request, profile, plan, filt, timings, counts, result)
    return result
