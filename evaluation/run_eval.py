"""Phase 4 Retrieval Evaluation Runner for Component C.

Usage:
    python evaluation/run_eval.py --dataset path/to/role7_queries.json
    python evaluation/run_eval.py --dataset evaluation/smoke_dataset.json

Expected `--dataset` JSON schema (Role 7 format):
    [
      {"query": "...", "user": "alice", "gold_chunk_ids": ["L2-SICK"]}
    ]
(Also accepts `{"smoke_test_only": true, "queries": [...]}` wrapper objects.)

Compares three retrieval variants:
  - Variant A: Fixed-size chunks with vector search only
  - Variant B: Section chunks with hybrid search (BM25 + vector + RRF, single query)
  - Variant C: Variant B plus query decomposition and bounded reformulation

IMPORTANT: Any synthetic or smoke dataset is prominently stamped `SMOKE TEST ONLY`
in the output and MUST NOT be used to justify any architectural or tuning decision.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from dataclasses import dataclass
from typing import Iterable

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from c_retrieval import Budget, Config, Identity, MockKB, Refinement, RetrievalRequest, load_chunks, retrieve  # noqa: E402
from c_retrieval.assembly import build_items  # noqa: E402
from c_retrieval.fusion import Hit, Merged, fuse, merge_sub_queries  # noqa: E402
from c_retrieval.models import Chunk, RetrievalPlan, SubQuery  # noqa: E402
from c_retrieval.planning import make_plan  # noqa: E402
from c_retrieval.query import classify, normalize  # noqa: E402
from c_retrieval.search import run_searches  # noqa: E402
from c_retrieval.security import build_filter  # noqa: E402
from c_retrieval.validation import validate  # noqa: E402

SMOKE_BANNER = (
    "*** SMOKE TEST ONLY — SYNTHETIC DATASET: "
    "DO NOT USE TO JUSTIFY ANY ARCHITECTURAL OR TUNING DECISION ***"
)


@dataclass(frozen=True)
class EvalCase:
    query: str
    user: str
    gold_chunk_ids: tuple[str, ...]
    missing_information: tuple[str, ...] = ()


@dataclass(frozen=True)
class VariantMetrics:
    variant: str
    label: str
    num_queries: int
    recall_at_5: float
    mrr: float
    p50_ms: float
    p95_ms: float

    def to_dict(self) -> dict:
        return {
            "variant": self.variant,
            "label": self.label,
            "num_queries": self.num_queries,
            "recall_at_5": round(self.recall_at_5, 4),
            "mrr": round(self.mrr, 4),
            "p50_ms": round(self.p50_ms, 3),
            "p95_ms": round(self.p95_ms, 3),
        }


# ============================================================================
# METRICS
# ============================================================================


def recall_at_k(retrieved_ids: list[str], gold_ids: Iterable[str], k: int = 5) -> float:
    gold = set(gold_ids)
    if not gold:
        return 1.0 if not retrieved_ids[:k] else 0.0
    top = set(retrieved_ids[:k])
    return len(top & gold) / len(gold)


def reciprocal_rank(retrieved_ids: list[str], gold_ids: Iterable[str]) -> float:
    gold = set(gold_ids)
    if not gold:
        return 1.0 if not retrieved_ids else 0.0
    for idx, cid in enumerate(retrieved_ids, start=1):
        if cid in gold:
            return 1.0 / idx
    return 0.0


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (pct / 100.0) * (len(ordered) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return ordered[lo]
    weight = pos - lo
    return ordered[lo] * (1.0 - weight) + ordered[hi] * weight


# ============================================================================
# DATASET LOADING & SMOKE-TEST DETECTION
# ============================================================================


def load_identities(path: str) -> dict[str, Identity]:
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    return {
        name: Identity(v["user_id"], v["tenant_id"], frozenset(v["subjects"]))
        for name, v in raw.items()
    }


def load_dataset(path: str, force_smoke: bool = False) -> tuple[list[EvalCase], bool]:
    with open(path, encoding="utf-8") as f:
        payload = json.load(f)

    is_smoke = force_smoke
    basename = os.path.basename(path).lower()
    if "smoke" in basename or "synthetic" in basename:
        is_smoke = True

    if isinstance(payload, dict):
        if payload.get("smoke_test_only") or payload.get("synthetic"):
            is_smoke = True
        records = payload.get("queries")
        if records is None:
            raise ValueError("Dataset JSON object must contain a 'queries' list.")
    elif isinstance(payload, list):
        records = payload
    else:
        raise ValueError("Dataset JSON must be a list of query objects or {'queries': [...]}.")

    cases: list[EvalCase] = []
    for idx, item in enumerate(records):
        if not isinstance(item, dict):
            raise ValueError(f"Dataset entry {idx} must be a JSON object.")
        for req_key in ("query", "user", "gold_chunk_ids"):
            if req_key not in item:
                raise ValueError(f"Dataset entry {idx} is missing required field '{req_key}'.")
        if item.get("smoke_test_only") or item.get("synthetic"):
            is_smoke = True
        cases.append(
            EvalCase(
                query=str(item["query"]),
                user=str(item["user"]),
                gold_chunk_ids=tuple(str(c) for c in item["gold_chunk_ids"]),
                missing_information=tuple(str(m) for m in item.get("missing_information", ())),
            )
        )
    if not cases:
        raise ValueError("Dataset contains zero query records.")
    return cases, is_smoke


# ============================================================================
# FIXED-SIZE CHUNKING FOR VARIANT A (STRICT TENANT + ACL ISOLATION)
# ============================================================================


def build_fixed_size_chunks(
    section_chunks: list[Chunk], window_chars: int = 90, overlap_chars: int = 15
) -> tuple[list[Chunk], dict[str, tuple[str, ...]]]:
    """Re-chunks documents into fixed-size character windows without ever crossing
    document, version, tenant, or `access_control` boundaries.

    Returns `(fixed_chunks, origin_map)` where `origin_map[fixed_chunk_id]` lists the
    original section `chunk_id`(s) whose character spans overlap that fixed window,
    allowing fair Recall@5 / MRR comparison against Role 7's `gold_chunk_ids`.
    """
    if window_chars <= 0 or overlap_chars < 0 or overlap_chars >= window_chars:
        raise ValueError("Require window_chars > 0 and 0 <= overlap_chars < window_chars.")

    groups: dict[tuple, list[Chunk]] = {}
    for ch in section_chunks:
        key = (ch.document_id, ch.document_version, ch.tenant_id, ch.access_control)
        groups.setdefault(key, []).append(ch)

    fixed_chunks: list[Chunk] = []
    origin_map: dict[str, tuple[str, ...]] = {}
    step = window_chars - overlap_chars

    for (doc_id, doc_ver, tenant_id, acl), members in groups.items():
        # Preserve original ordering within the same security/document domain
        spans: list[tuple[int, int, Chunk]] = []
        buf_parts: list[str] = []
        cursor = 0
        for ch in members:
            if buf_parts:
                buf_parts.append(" ")
                cursor += 1
            start = cursor
            buf_parts.append(ch.text)
            cursor += len(ch.text)
            spans.append((start, cursor, ch))
        full_text = "".join(buf_parts)
        if not full_text:
            continue

        win_idx = 0
        pos = 0
        while pos < len(full_text):
            end = min(pos + window_chars, len(full_text))
            slice_text = full_text[pos:end].strip()
            if slice_text:
                overlapping = [
                    ch for s_start, s_end, ch in spans if s_start < end and s_end > pos
                ]
                primary = overlapping[0]
                fid = f"FIX-{doc_id}-{doc_ver}-{abs(hash((tenant_id, acl))) % 10000:04d}-{win_idx}"
                fixed_chunks.append(
                    Chunk(
                        chunk_id=fid,
                        document_id=doc_id,
                        document_version=doc_ver,
                        text=slice_text,
                        page_number=primary.page_number,
                        parent_id=None,
                        section_path=(),
                        tenant_id=tenant_id,
                        access_control=acl,
                        metadata=dict(primary.metadata),
                        provenance=dict(primary.provenance),
                        block_id=primary.block_id,
                        location=dict(primary.location) if primary.location is not None else None,
                    )
                )
                origin_map[fid] = tuple(dict.fromkeys(ch.chunk_id for ch in overlapping))
                win_idx += 1
            if end >= len(full_text):
                break
            pos += step

    return fixed_chunks, origin_map


# ============================================================================
# VARIANT RUNNERS (A, B, C — ZERO GOLD-LABEL LEAKAGE)
# ============================================================================


def _run_variant_a_query(
    req: RetrievalRequest,
    fixed_kb: MockKB,
    origin_map: dict[str, tuple[str, ...]],
    config: Config,
) -> list[str]:
    """Variant A: Fixed-size chunks with vector search only (no BM25, no decomposition)."""
    validate(req, config)
    norm_q = normalize(req.query)
    filt = build_filter(req.identity)
    vec_hits = fixed_kb.vector_search(norm_q, filt, config.top_k_per_list)
    hits = [Hit(rc.chunk_id, rc.score, None, rc.score) for rc in vec_hits[: config.final_top_k]]
    merged = merge_sub_queries({"q1": hits}, req.budget.max_chunks)
    fetched = fixed_kb.get_chunks([m.chunk_id for m in merged], filt)
    items = build_items(merged, fetched, set())

    # Map fixed-window IDs back to unique source chunk_ids in rank order
    mapped: list[str] = []
    seen: set[str] = set()
    for it in items:
        for src_id in origin_map.get(it.chunk_id, (it.chunk_id,)):
            if src_id not in seen:
                seen.add(src_id)
                mapped.append(src_id)
    return mapped


def _run_variant_b_query(req: RetrievalRequest, section_kb, config: Config) -> list[str]:
    """Variant B: Section chunks with hybrid search (BM25 + vector + RRF), single query."""
    validate(req, config)
    norm_q = normalize(req.query)
    plan = RetrievalPlan(
        strategy="HYBRID",
        sub_queries=(SubQuery("q1", norm_q),),
        top_k_per_list=config.top_k_per_list,
        final_top_k=config.final_top_k,
    )
    filt = build_filter(req.identity)
    timeout_s = min(config.per_search_timeout_ms, req.budget.deadline_ms) / 1000.0
    lists, _ = run_searches(section_kb, plan, filt, plan.top_k_per_list, timeout_s)
    per_sub = {
        sid: fuse(lst.get("keyword"), lst.get("vector"), config.rrf_k, plan.final_top_k)
        for sid, lst in lists.items()
    }
    merged = merge_sub_queries(per_sub, req.budget.max_chunks)
    chunks = section_kb.get_chunks([m.chunk_id for m in merged], filt)
    parent_ids = [c.parent_id for c in chunks.values() if c.parent_id]
    visible_parents = set(section_kb.get_chunks(parent_ids, filt)) if parent_ids else set()
    items = build_items(merged, chunks, visible_parents)
    return [it.chunk_id for it in items]


def _run_variant_c_query(
    req: RetrievalRequest,
    section_kb,
    config: Config,
    missing_hint: tuple[str, ...] = (),
) -> list[str]:
    """Variant C: Section chunks + hybrid + query decomposition + bounded reformulation.

    Never inspects `gold_chunk_ids`. Refinement triggers strictly from either:
      - explicit `missing_information` supplied on the eval item (simulating D's signal), or
      - query-side uncovered decomposed sub-queries (a planned sub-query `q_i` returned 0 hits).
    """
    initial = retrieve(req, section_kb, config)
    collected = [r.chunk_id for r in initial.results]
    seen = set(collected)

    norm_q = normalize(req.query)
    planned = make_plan(norm_q, classify(norm_q), config)
    covered_subs = {sid for r in initial.results for sid in r.sub_query_ids}
    uncovered_texts = tuple(sq.text for sq in planned.sub_queries if sq.id not in covered_subs)
    gaps = missing_hint or uncovered_texts

    if not gaps and initial.results:
        return collected

    for attempt in range(1, config.max_refinement_attempts + 1):
        ref_req = RetrievalRequest(
            request_id=f"{req.request_id}-r{attempt}",
            trace_id=req.trace_id,
            query=req.query,
            identity=req.identity,
            budget=req.budget,
            refinement=Refinement(attempt=attempt, missing_information=gaps, seen_chunk_ids=frozenset(seen)),
        )
        step = retrieve(ref_req, section_kb, config)
        if step.status in ("exhausted", "error", "empty"):
            break
        for r in step.results:
            if r.chunk_id not in seen:
                seen.add(r.chunk_id)
                collected.append(r.chunk_id)
    return collected


def evaluate_variants(
    cases: list[EvalCase],
    section_chunks: list[Chunk],
    users: dict[str, Identity],
    config: Config = Config(),
) -> list[VariantMetrics]:
    section_kb = MockKB(section_chunks)
    fixed_chunks, origin_map = build_fixed_size_chunks(section_chunks)
    fixed_kb = MockKB(fixed_chunks)

    runners = [
        (
            "A",
            "Fixed-size chunks + vector only",
            lambda req, case: _run_variant_a_query(req, fixed_kb, origin_map, config),
        ),
        (
            "B",
            "Section chunks + hybrid",
            lambda req, case: _run_variant_b_query(req, section_kb, config),
        ),
        (
            "C",
            "Section chunks + hybrid + decomposition & reformulation",
            lambda req, case: _run_variant_c_query(req, section_kb, config, case.missing_information),
        ),
    ]

    summary: list[VariantMetrics] = []
    for code, label, fn in runners:
        recalls: list[float] = []
        rrs: list[float] = []
        latencies_ms: list[float] = []
        for idx, case in enumerate(cases):
            if case.user not in users:
                raise KeyError(f"Unknown user '{case.user}' in dataset item {idx}.")
            req = RetrievalRequest(
                request_id=f"eval-{code}-{idx}",
                trace_id=f"trace-{code}-{idx}",
                query=case.query,
                identity=users[case.user],
                budget=Budget(1500, 30),
            )
            t0 = time.perf_counter()
            retrieved_ids = fn(req, case)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

            recalls.append(recall_at_k(retrieved_ids, case.gold_chunk_ids, k=5))
            rrs.append(reciprocal_rank(retrieved_ids, case.gold_chunk_ids))
            latencies_ms.append(elapsed_ms)

        n = len(cases)
        summary.append(
            VariantMetrics(
                variant=code,
                label=label,
                num_queries=n,
                recall_at_5=sum(recalls) / n,
                mrr=sum(rrs) / n,
                p50_ms=percentile(latencies_ms, 50.0),
                p95_ms=percentile(latencies_ms, 95.0),
            )
        )
    return summary


def format_report(metrics: list[VariantMetrics], dataset_path: str, is_smoke: bool) -> str:
    lines: list[str] = []
    if is_smoke:
        lines.append(SMOKE_BANNER)
        lines.append("")
    tag = " [SMOKE TEST ONLY]" if is_smoke else ""
    lines.append(f"Dataset: {dataset_path}{tag} ({metrics[0].num_queries if metrics else 0} queries)")
    lines.append("")
    header = f"{'Var':<4} {'Description':<56} {'Recall@5':>9} {'MRR':>8} {'p50(ms)':>9} {'p95(ms)':>9}"
    lines.append(header)
    lines.append("-" * len(header))
    for m in metrics:
        lines.append(
            f"{m.variant:<4} {m.label:<56} {m.recall_at_5:>9.4f} {m.mrr:>8.4f} {m.p50_ms:>9.3f} {m.p95_ms:>9.3f}"
        )
    if is_smoke:
        lines.append("")
        lines.append(SMOKE_BANNER)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate Component C retrieval variants A, B, and C.")
    parser.add_argument(
        "--dataset",
        required=True,
        help="Path to Role 7 labelled query JSON ([{'query', 'user', 'gold_chunk_ids'}, ...]).",
    )
    parser.add_argument(
        "--kb",
        default=os.path.join(ROOT_DIR, "mocks", "mock_kb.json"),
        help="Path to chunk JSON fixture (default: mocks/mock_kb.json).",
    )
    parser.add_argument(
        "--identities",
        default=os.path.join(ROOT_DIR, "mocks", "identities.json"),
        help="Path to identities JSON fixture (default: mocks/identities.json).",
    )
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="Explicitly stamp output as SMOKE TEST ONLY.",
    )
    parser.add_argument(
        "--json-out",
        help="Optional file path to write structured JSON evaluation output.",
    )
    args = parser.parse_args(argv)

    cases, is_smoke = load_dataset(args.dataset, force_smoke=args.smoke)
    section_chunks = load_chunks(args.kb)
    users = load_identities(args.identities)
    metrics = evaluate_variants(cases, section_chunks, users)

    print(format_report(metrics, args.dataset, is_smoke))

    if args.json_out:
        out_payload = {
            "dataset": args.dataset,
            "smoke_test_only": is_smoke,
            "warning": SMOKE_BANNER if is_smoke else None,
            "variants": [m.to_dict() for m in metrics],
        }
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(out_payload, f, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
