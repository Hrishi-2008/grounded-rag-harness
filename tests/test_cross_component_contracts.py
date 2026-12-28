"""Phase 3 Task 2 proof tests: boundary hardening for Component D & E contracts."""
from __future__ import annotations

import math

from c_retrieval import Budget, ComponentBAdapter, Identity, RetrievalRequest, retrieve
from c_retrieval.contract import validate_result_dict


def test_whitespace_only_identity_fields_and_invalid_budgets_rejected_without_backend_call(kb):
    bad_identities = [
        Identity("   ", "acme", frozenset({"staff"})),
        Identity("alice", "   ", frozenset({"staff"})),
        Identity("alice", "acme", frozenset({"   "})),
        Identity("alice", "acme", frozenset({"staff", ""})),
    ]
    for bad_ident in bad_identities:
        req = RetrievalRequest("req-1", "tr-1", "annual leave", bad_ident, Budget(1500, 10))
        res = retrieve(req, kb)
        assert res.status == "error" and res.error.code == "missing_identity" and not res.error.retryable

    bad_budgets = [
        Budget(deadline_ms=True, max_chunks=10),   # type: ignore[arg-type]
        Budget(deadline_ms=1500, max_chunks=0),
        Budget(deadline_ms=1500, max_chunks=-5),
        Budget(deadline_ms=1500, max_chunks=True),  # type: ignore[arg-type]
    ]
    valid_ident = Identity("alice", "acme", frozenset({"staff"}))
    for bad_budget in bad_budgets:
        req = RetrievalRequest("req-1", "tr-1", "annual leave", valid_ident, bad_budget)
        res = retrieve(req, kb)
        assert res.status == "error" and res.error.code == "invalid_budget" and not res.error.retryable

    assert kb.calls == []


def test_non_finite_backend_scores_fail_cleanly_and_never_reach_output():
    class NaNVectorB:
        def keyword_search(self, query, flt, top_k):
            return [("C-1", 3.25)]

        def vector_search(self, query, flt, top_k):
            return [("C-1", float("nan"))]

        def get_chunks(self, ids, flt):
            return [
                {
                    "chunk_id": "C-1",
                    "document_id": "DOC-1",
                    "document_version": "v1",
                    "text": "Annual leave policy",
                    "page_number": 1,
                    "tenant_id": "acme",
                    "access_control": ["staff"],
                }
            ]

    ident = Identity("alice", "acme", frozenset({"staff"}))
    req = RetrievalRequest("req-nan", "tr-nan", "annual leave", ident, Budget())

    # Vector engine returns NaN -> degraded to keyword_only; NaN never enters ResultItem
    kb_degraded = ComponentBAdapter(NaNVectorB())
    res = retrieve(req, kb_degraded)
    assert res.status == "completed"
    assert "degraded:keyword_only" in res.warnings
    assert res.results[0].vector_score is None
    assert math.isfinite(res.results[0].keyword_score)
    assert validate_result_dict(res.to_dict()) == []

    # Both engines return non-finite scores -> retryable backend_failure
    class BothInfB(NaNVectorB):
        def keyword_search(self, query, flt, top_k):
            return [("C-1", float("inf"))]

    res_err = retrieve(req, ComponentBAdapter(BothInfB()))
    assert res_err.status == "error" and res_err.error.code == "backend_failure" and res_err.error.retryable


def test_contract_validator_rejects_nan_inf_scores_and_bool_fused_rank(kb, make_request):
    valid = retrieve(make_request("annual leave days"), kb).to_dict()

    for bad_score in (float("nan"), float("inf"), float("-inf"), True):
        bad_item = dict(valid["results"][0], vector_score=bad_score)
        problems = validate_result_dict(dict(valid, results=[bad_item]))
        assert any("vector_score" in p for p in problems)

    bool_rank_item = dict(valid["results"][0], fused_rank=True)
    assert any("fused_rank" in p for p in validate_result_dict(dict(valid, results=[bool_rank_item])))

    blank_qid = dict(valid, query_id="   ")
    assert any("query_id" in p for p in validate_result_dict(blank_qid))


# ============================================================================
# TASK 3: TEST-ONLY FAKES MATCHING COMPONENT E CALLER & COMPONENT D CONSUMER
# ============================================================================


def _simulate_component_e_call(
    kb,
    *,
    run_id: str,
    trace_id: str,
    query: str,
    user_id: str,
    tenant_id: str,
    subjects: frozenset[str],
    remaining_ms: int,
    max_chunks: int = 30,
    attempt: int = 1,
    missing: tuple[str, ...] = (),
    seen: tuple[str, ...] = (),
):
    """Test-only fake mirroring `origin/Component-E:component_e/retrieval.py:ComponentC.retrieve`."""
    from importlib import import_module

    api = import_module("c_retrieval")
    refinement = (
        api.Refinement(
            attempt=attempt - 1,
            missing_information=missing,
            seen_chunk_ids=frozenset(seen),
        )
        if attempt > 1
        else None
    )
    request = api.RetrievalRequest(
        request_id=run_id,
        trace_id=trace_id,
        query=query,
        identity=api.Identity(user_id=user_id, tenant_id=tenant_id, subjects=subjects),
        budget=api.Budget(deadline_ms=remaining_ms, max_chunks=max_chunks),
        refinement=refinement,
    )
    result = api.retrieve(request, kb)

    # Exact post-conditions enforced by Component E's `ComponentC.retrieve`
    assert result.query_id == request.request_id
    assert result.original_query == request.query
    assert result.status in ("completed", "empty", "exhausted", "error")
    assert len(result.results) <= max_chunks

    if result.status != "completed":
        return result.status, (), result

    refs = tuple(item.chunk_id for item in result.results)
    assert refs
    assert all(isinstance(ref, str) and ref.strip() for ref in refs)
    assert len(set(refs)) == len(refs)
    return "completed", refs, result


def test_component_e_caller_contract_including_unmodified_original_query_and_expired_budget(kb):
    # Query with surrounding whitespace + fullwidth digits (normalized internally, preserved on wire)
    raw_query = "  How many \uff11\uff10 sick days do I get?  "
    status, refs, result = _simulate_component_e_call(
        kb,
        run_id="run-e1",
        trace_id="trace-e1",
        query=raw_query,
        user_id="alice",
        tenant_id="acme",
        subjects=frozenset({"staff"}),
        remaining_ms=1200,
        max_chunks=4,
        attempt=1,
    )
    assert status == "completed"
    assert result.original_query == raw_query
    assert "L2-SICK" in refs and len(refs) <= 4

    # Attempt 2 (`Refinement(attempt=1)` in C) never repeats seen references
    status2, refs2, _ = _simulate_component_e_call(
        kb,
        run_id="run-e1",
        trace_id="trace-e1",
        query=raw_query,
        user_id="alice",
        tenant_id="acme",
        subjects=frozenset({"staff"}),
        remaining_ms=900,
        max_chunks=30,
        attempt=2,
        missing=("medical certificate",),
        seen=refs,
    )
    assert status2 in ("completed", "empty", "exhausted")
    assert not (set(refs) & set(refs2))

    # Expired budget (`remaining_ms == 0`) returns non-raising error status cleanly
    exp_status, exp_refs, exp_res = _simulate_component_e_call(
        kb,
        run_id="run-e2",
        trace_id="trace-e2",
        query="annual leave",
        user_id="alice",
        tenant_id="acme",
        subjects=frozenset({"staff"}),
        remaining_ms=0,
    )
    assert exp_status == "error" and exp_refs == () and exp_res.error.code == "invalid_budget"


def _simulate_component_d_consumer(payload: dict) -> dict:
    """Test-only fake mirroring `origin/Component-D:component_d/adapters.py:from_component_c_dict`."""
    assert isinstance(payload, dict)
    qid = payload.get("query_id")
    assert isinstance(qid, str) and qid.strip()
    assert isinstance(payload.get("original_query", ""), str)
    assert payload.get("status") in {"completed", "empty", "exhausted", "error"}
    assert payload.get("retrieval_strategy") in {"hybrid", "keyword"}

    candidates = []
    for item in payload.get("results", []):
        assert isinstance(item["chunk_id"], str) and item["chunk_id"].strip()
        assert isinstance(item["document_id"], str) and item["document_id"].strip()
        assert isinstance(item["document_version"], str) and item["document_version"].strip()
        assert isinstance(item["text"], str)
        assert item["page_number"] is None or (isinstance(item["page_number"], int) and item["page_number"] >= 1)
        for sk in ("vector_score", "keyword_score"):
            if item[sk] is not None:
                assert isinstance(item[sk], float) and math.isfinite(item[sk])
        candidates.append(
            {
                "chunk_id": item["chunk_id"],
                "page_number": item["page_number"],
                "block_id": item.get("block_id"),
                "location": item.get("location"),
                "section_path": tuple(item.get("section_path") or ()),
                "sub_query_ids": tuple(item.get("sub_query_ids") or ()),
            }
        )
    return {"request_id": qid, "upstream_status": payload["status"], "candidates": candidates}


def test_component_d_adapter_consumer_contract_on_pdf_and_non_pdf_results():
    class MixedFormatB:
        def keyword_search(self, query, flt, top_k):
            return [("PDF-C", 4.1), ("DOCX-C", 3.7)]

        def vector_search(self, query, flt, top_k):
            return [("DOCX-C", 0.85), ("PDF-C", 0.81)]

        def get_chunks(self, ids, flt):
            data = {
                "PDF-C": {
                    "chunk_id": "PDF-C",
                    "document_id": "DOC10",
                    "document_version": "v2",
                    "text": "PDF leave policy rule.",
                    "page_number": 2,
                    "block_id": "p2-b1",
                    "location": {"kind": "page", "start": 2, "end": 2, "ref": None},
                    "section_path": ["Leave"],
                    "tenant_id": "acme",
                    "access_control": ["staff"],
                },
                "DOCX-C": {
                    "chunk_id": "DOCX-C",
                    "document_id": "DOC11",
                    "document_version": "v1",
                    "text": "DOCX leave handbook rule.",
                    "page_number": None,
                    "block_id": "s1-b4",
                    "location": {"kind": "paragraphs", "start": 4, "end": 5, "ref": None},
                    "section_path": ["Handbook", "Leave"],
                    "tenant_id": "acme",
                    "access_control": ["staff"],
                },
            }
            return [data[i] for i in ids if i in data]

    kb = ComponentBAdapter(MixedFormatB())
    ident = Identity("alice", "acme", frozenset({"staff"}))
    res = retrieve(RetrievalRequest("req-d1", "tr-d1", "leave policy rule", ident, Budget()), kb)
    parsed = _simulate_component_d_consumer(res.to_dict())

    assert parsed["upstream_status"] == "completed"
    by_id = {c["chunk_id"]: c for c in parsed["candidates"]}
    assert by_id["PDF-C"]["page_number"] == 2 and by_id["PDF-C"]["block_id"] == "p2-b1"
    assert by_id["DOCX-C"]["page_number"] is None and by_id["DOCX-C"]["location"]["kind"] == "paragraphs"
