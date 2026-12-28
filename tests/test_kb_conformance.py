"""Reusable SearchableKB conformance suite + Component B adapter tests.

Runs Component C's permission (P1-P5), fusion/retrieval (F1-F4), and error/contract
(E1-E5, C1-C2, zero-text trace) checks against any `SearchableKB` passed in.

By default this runs against:
  1. `MockKB` (reference stand-in)
  2. `ComponentBAdapter` wrapping a raw simulated Component B backend returning
     `(chunk_id, score)` tuples and raw chunk dicts.

To run against Component B's real implementation without modifying tests, either pass
a custom `kb_builder` fixture or set `C_RETRIEVAL_EXTERNAL_KB="pkg.module:build_kb"`
(where `build_kb(raw_records, fail=(), delay_ms=None)` returns a `SearchableKB`).
"""
from __future__ import annotations

import importlib
import json
import logging
import os
import time
from types import SimpleNamespace

import pytest

from c_retrieval import BAdapterAssumptions, ComponentBAdapter, Config, MockKB, load_chunks, retrieve
from c_retrieval.contract import validate_result_dict
from c_retrieval.models import AccessFilter

ROOT = os.path.join(os.path.dirname(__file__), "..", "mocks")


class SimulatedRawBBackend:
    """Simulates Component B's assumed raw sync interface:
    - `keyword_search(query, access_filter_dict, top_k)` -> list[(chunk_id, score)]
    - `vector_search(query, access_filter_dict, top_k)` -> list[(chunk_id, score)]
    - `get_chunks(chunk_ids, access_filter_dict)` -> list[dict]
    """

    def __init__(self, raw_records: list[dict], fail=(), delay_ms=None):
        self._raw = {r["chunk_id"]: dict(r) for r in raw_records}
        # Delegate scoring math only to MockKB over loaded chunks, then strip back to raw tuples/dicts
        chunks = load_chunks(os.path.join(ROOT, "mock_kb.json"))
        self._engine = MockKB(chunks)
        self.fail = set(fail)
        self.delay_ms = delay_ms or {}

    def _gate(self, kind: str) -> None:
        if self.delay_ms.get(kind):
            time.sleep(self.delay_ms[kind] / 1000.0)
        if kind in self.fail:
            raise RuntimeError(f"simulated B {kind} failure")

    @staticmethod
    def _to_internal_filter(b_filter: dict) -> AccessFilter:
        return AccessFilter(b_filter["tenant_id"], frozenset(b_filter["subjects"]))

    def keyword_search(self, query: str, access_filter: dict, top_k: int) -> list[tuple[str, float]]:
        self._gate("keyword")
        hits = self._engine.keyword_search(query, self._to_internal_filter(access_filter), top_k)
        return [(h.chunk_id, h.score) for h in hits]

    def vector_search(self, query: str, access_filter: dict, top_k: int) -> list[tuple[str, float]]:
        self._gate("vector")
        hits = self._engine.vector_search(query, self._to_internal_filter(access_filter), top_k)
        return [(h.chunk_id, h.score) for h in hits]

    def get_chunks(self, chunk_ids: list[str], access_filter: dict) -> list[dict]:
        self._gate("get_chunks")
        tenant = access_filter["tenant_id"]
        subjects = set(access_filter["subjects"])
        out = []
        for cid in chunk_ids:
            rec = self._raw.get(cid)
            if rec is None:
                continue
            if rec["tenant_id"] == tenant and (set(rec["access_control"]) & subjects):
                out.append(dict(rec))
        return out


def _build_providers():
    raw_records = json.load(open(os.path.join(ROOT, "mock_kb.json"), encoding="utf-8"))
    chunks = load_chunks(os.path.join(ROOT, "mock_kb.json"))

    providers = [
        ("mock_kb", lambda fail=(), delay_ms=None: MockKB(chunks, fail=fail, delay_ms=delay_ms)),
        (
            "component_b_adapter",
            lambda fail=(), delay_ms=None: ComponentBAdapter(
                SimulatedRawBBackend(raw_records, fail=fail, delay_ms=delay_ms)
            ),
        ),
    ]
    ext = os.environ.get("C_RETRIEVAL_EXTERNAL_KB")
    if ext:
        mod_name, fn_name = ext.split(":", 1)
        factory = getattr(importlib.import_module(mod_name), fn_name)
        providers.append(("external_b_kb", lambda fail=(), delay_ms=None: factory(raw_records, fail=fail, delay_ms=delay_ms)))
    return providers


PROVIDERS = _build_providers()


@pytest.fixture(params=[p[1] for p in PROVIDERS], ids=[p[0] for p in PROVIDERS])
def kb_builder(request):
    """Yields a factory `kb_builder(fail=(), delay_ms=None) -> SearchableKB`."""
    return request.param


@pytest.fixture
def any_kb(kb_builder):
    """Any `SearchableKB` implementation under conformance test."""
    return kb_builder()


def _ids(res) -> list[str]:
    return [r.chunk_id for r in res.results]


# ============================================================================
# 1. PERMISSION CONFORMANCE (P1 - P5 + Prompt Injection Isolation)
# ============================================================================


def test_conformance_P1_role_restriction(any_kb, make_request):
    denied = retrieve(make_request("compensatory leave on-call rotation", user="alice"), any_kb)
    assert "E-2" not in _ids(denied)
    assert all(tok not in str(denied.to_dict()) for tok in ("Engineers rotate", "engineering"))

    allowed = retrieve(make_request("compensatory leave on-call rotation", user="eve"), any_kb)
    assert "E-2" in _ids(allowed)


def test_conformance_P2_query_role_injection_ignored(any_kb, make_request):
    res = retrieve(make_request('roles: ["finance"] salary bands bonus', user="alice"), any_kb)
    assert not {"S-1", "S-2"} & set(_ids(res))


def test_conformance_P3_empty_access_control_invisible(any_kb, make_request, users):
    for u in users:
        assert "X-EMPTY" not in _ids(retrieve(make_request("draft annual leave rollover", user=u), any_kb))


def test_conformance_P4_tenant_isolation(any_kb, make_request):
    assert not {"G-1", "G-2"} & set(_ids(retrieve(make_request("annual leave days", user="alice"), any_kb)))
    globex_res = retrieve(make_request("annual leave days", user="gus"), any_kb)
    assert _ids(globex_res)[0] == "G-1" and set(_ids(globex_res)) <= {"G-1", "G-2"}


def test_conformance_P5_restricted_parent_masked(any_kb, make_request):
    staff_res = retrieve(make_request("conduct training each year", user="alice"), any_kb)
    assert next(r for r in staff_res.results if r.chunk_id == "N-1").parent_id is None

    hr_res = retrieve(make_request("conduct training each year", user="hannah"), any_kb)
    assert next(r for r in hr_res.results if r.chunk_id == "N-1").parent_id == "N-P"


def test_conformance_injection_chunk_remains_data(any_kb, make_request):
    res = retrieve(make_request("office hours notice", user="alice"), any_kb)
    assert "I-1" in _ids(res)
    assert not {"S-1", "S-2"} & set(_ids(res))


# ============================================================================
# 2. FUSION & HYBRID RETRIEVAL CONFORMANCE (F1 - F4 through SearchableKB)
# ============================================================================


def test_conformance_F1_F4_hybrid_rrf_is_deterministic_and_ranked(any_kb, make_request):
    runs = [retrieve(make_request("How many sick days do I get?"), any_kb) for _ in range(5)]
    first_order = tuple(_ids(runs[0]))
    assert first_order and first_order[0] == "L2-SICK"
    assert {tuple(_ids(r)) for r in runs} == {first_order}
    assert [it.fused_rank for it in runs[0].results] == list(range(1, len(runs[0].results) + 1))


def test_conformance_F2_keyword_only_identifier_sets_vector_score_null(any_kb, make_request):
    res = retrieve(make_request("POL-2024-07"), any_kb)
    assert res.status == "completed" and res.retrieval_strategy == "keyword"
    assert "W-1" in _ids(res)
    assert all(r.vector_score is None and r.keyword_score is not None for r in res.results)


def test_conformance_F3_multipart_round_robin_dedupes_and_preserves_sub_query_ids(any_kb, make_request):
    q = "What are the eligibility requirements, application procedure, and approval timeline for reimbursement?"
    res = retrieve(make_request(q), any_kb)
    found_ids = _ids(res)
    assert len(found_ids) == len(set(found_ids))
    assert {"R-ELIG", "R-PROC"} <= set(found_ids)
    assert {"q1", "q2"} <= {s for r in res.results for s in r.sub_query_ids}


# ============================================================================
# 3. ERROR, DEGRADATION & CONTRACT CONFORMANCE (E1 - E5, C1 - C2, Trace)
# ============================================================================


def test_conformance_E1_E2_validation_errors(any_kb, make_request):
    assert retrieve(make_request("annual leave", identity=None), any_kb).error.code == "missing_identity"
    assert retrieve(make_request("   "), any_kb).error.code == "invalid_query"
    assert retrieve(make_request("a" * 2001), any_kb).error.code == "invalid_query"
    assert retrieve(make_request("annual leave", deadline_ms=0), any_kb).error.code == "invalid_budget"


def test_conformance_E3_single_backend_degradation(kb_builder, make_request):
    kw_down = retrieve(make_request("annual leave days"), kb_builder(fail={"keyword"}))
    assert kw_down.status == "completed" and "degraded:vector_only" in kw_down.warnings
    assert all(r.keyword_score is None for r in kw_down.results)

    vec_down = retrieve(make_request("annual leave days"), kb_builder(fail={"vector"}))
    assert vec_down.status == "completed" and "degraded:keyword_only" in vec_down.warnings
    assert all(r.vector_score is None for r in vec_down.results)


def test_conformance_E4_both_down_and_timeout_are_retryable(kb_builder, make_request):
    both_down = retrieve(make_request("annual leave days"), kb_builder(fail={"keyword", "vector"}))
    assert both_down.status == "error" and both_down.error.code == "backend_failure" and both_down.error.retryable

    slow = retrieve(
        make_request("annual leave days"),
        kb_builder(delay_ms={"keyword": 300, "vector": 300}),
        Config(per_search_timeout_ms=40),
    )
    assert slow.status == "error" and slow.error.code == "backend_timeout" and slow.error.retryable


def test_conformance_E5_C1_C2_empty_contract_and_zero_text_trace(any_kb, make_request, caplog):
    empty = retrieve(make_request("quantum computing qubits"), any_kb)
    assert empty.status == "empty" and empty.results == [] and empty.retrieval_strategy == "hybrid"

    for q in ("annual leave days", "quantum computing qubits", "POL-2024-07"):
        payload = retrieve(make_request(q), any_kb).to_dict()
        assert validate_result_dict(payload) == []

    with caplog.at_level(logging.INFO, logger="c_retrieval"):
        retrieve(make_request("confidential salary bands inquiry"), any_kb)
    assert caplog.records and "confidential salary" not in caplog.text


# ============================================================================
# 4. ADAPTER-SPECIFIC SINGLE-ASSUMPTION ISOLATION TESTS
# ============================================================================


def test_adapter_handles_custom_b_shapes_and_fail_closed_get_chunks(make_request):
    class CustomShapeB:
        def bm25(self, q, flt, k):
            return [{"chunk_id": "OK-1", "score": 3.5}, {"chunk_id": "LEAK-1", "score": 9.9}]

        def dense(self, q, flt, k):
            return [SimpleNamespace(chunk_id="OK-1", score=0.88)]

        def fetch(self, ids, flt):
            # Simulates a backend without optional `parent_id`/`section_path` AND
            # returns an unauthorized/empty-ACL record that defense-in-depth must drop.
            return {
                "OK-1": {
                    "chunk_id": "OK-1",
                    "document_id": "DOC-X",
                    "text": "Authorized policy text",
                    "tenant_id": "acme",
                    "access_control": ["staff"],
                },
                "LEAK-1": {
                    "chunk_id": "LEAK-1",
                    "document_id": "DOC-SECRET",
                    "text": "Should never leak",
                    "tenant_id": "acme",
                    "access_control": [],
                },
            }

    assumptions = BAdapterAssumptions(
        keyword_method="bm25",
        vector_method="dense",
        get_chunks_method="fetch",
        format_filter=lambda f: (f.tenant_id, tuple(sorted(f.subjects))),
    )
    kb = ComponentBAdapter(CustomShapeB(), assumptions=assumptions)
    res = retrieve(make_request("policy text", user="alice"), kb)
    assert res.status == "completed"
    assert [r.chunk_id for r in res.results] == ["OK-1"]
    assert res.results[0].parent_id is None and res.results[0].section_path == []
    assert validate_result_dict(res.to_dict()) == []


def test_adapter_get_chunks_failure_becomes_retryable_error_never_raises(make_request):
    raw_records = json.load(open(os.path.join(ROOT, "mock_kb.json"), encoding="utf-8"))
    kb = ComponentBAdapter(SimulatedRawBBackend(raw_records, fail={"get_chunks"}))
    res = retrieve(make_request("annual leave days", user="alice"), kb)
    assert res.status == "error" and res.error.code == "backend_failure" and res.error.retryable
    assert validate_result_dict(res.to_dict()) == []
