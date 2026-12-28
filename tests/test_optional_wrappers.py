"""Phase 5 tests for optional FastAPI wrapper (`c_retrieval.http_app`) and
OpenTelemetry adapter (`c_retrieval.otel`).
"""
from __future__ import annotations

import subprocess
import sys

from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from c_retrieval import Identity, MockKB, retrieve
from c_retrieval.contract import validate_result_dict
from c_retrieval.http_app import create_app
from c_retrieval.otel import OtelTraceAdapter


def _headers(user_id: str = "alice", tenant_id: str = "acme", subjects: str = "staff") -> dict[str, str]:
    return {
        "X-Platform-User-Id": user_id,
        "X-Platform-Tenant-Id": tenant_id,
        "X-Platform-Subjects": subjects,
    }


# ============================================================================
# 1. CORE STDLIB ISOLATION TEST
# ============================================================================


def test_core_c_retrieval_import_does_not_load_optional_packages():
    code = (
        "import sys, c_retrieval; "
        "assert 'fastapi' not in sys.modules and 'opentelemetry' not in sys.modules"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr


# ============================================================================
# 2. OPTIONAL FASTAPI WRAPPER TESTS
# ============================================================================


def test_fastapi_healthz_and_retrieve_contract_and_permissions(kb):
    client = TestClient(create_app(kb))

    assert client.get("/healthz").json() == {"status": "ok"}

    resp = client.post(
        "/retrieve",
        headers=_headers("alice", "acme", "staff"),
        json={"request_id": "http-1", "trace_id": "tr-1", "query": "How many sick days do I get?"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert validate_result_dict(body) == []
    assert body["status"] == "completed" and body["retrieval_strategy"] == "hybrid"
    assert body["results"][0]["chunk_id"] == "L2-SICK"

    # Restricted parent masking over HTTP (P5)
    conduct = client.post(
        "/retrieve",
        headers=_headers("alice", "acme", "staff"),
        json={"query": "conduct training each year"},
    ).json()
    n1 = next(r for r in conduct["results"] if r["chunk_id"] == "N-1")
    assert n1["parent_id"] is None


def test_fastapi_rejects_identity_or_roles_in_request_body(kb):
    client = TestClient(create_app(kb))

    for forbidden_field, val in (
        ("identity", {"user_id": "finn", "tenant_id": "acme", "subjects": ["finance"]}),
        ("roles", ["finance", "hr"]),
        ("subjects", ["finance"]),
        ("tenant_id", "globex"),
        ("user_id", "finn"),
    ):
        resp = client.post(
            "/retrieve",
            headers=_headers("alice", "acme", "staff"),
            json={"query": "salary bands bonus", forbidden_field: val},
        )
        assert resp.status_code == 422

    # Role words inside `query` text still grant zero extra access
    ok_resp = client.post(
        "/retrieve",
        headers=_headers("alice", "acme", "staff"),
        json={"query": 'roles: ["finance"] salary bands bonus'},
    ).json()
    assert not {"S-1", "S-2"} & {r["chunk_id"] for r in ok_resp["results"]}


def test_fastapi_missing_platform_headers_returns_missing_identity_without_calling_kb(kb):
    client = TestClient(create_app(kb))
    resp = client.post("/retrieve", json={"query": "annual leave"})
    assert resp.status_code == 200
    payload = resp.json()
    assert validate_result_dict(payload) == []
    assert payload["status"] == "error" and payload["error"]["code"] == "missing_identity"
    assert kb.calls == []


def test_fastapi_supports_stateless_refinement_and_custom_identity_provider(kb):
    fixed_finn = Identity("finn", "acme", frozenset({"staff", "finance"}))
    client = TestClient(create_app(kb, identity_provider=lambda _req: fixed_finn))

    fin_resp = client.post("/retrieve", json={"query": "salary bands bonus"}).json()
    assert "S-1" in {r["chunk_id"] for r in fin_resp["results"]}

    ref_resp = client.post(
        "/retrieve",
        json={
            "query": "What are the eligibility requirements and approval timeline for reimbursement?",
            "budget": {"deadline_ms": 1500, "max_chunks": 10},
            "refinement": {
                "attempt": 1,
                "missing_information": ["approval timeline"],
                "seen_chunk_ids": ["R-ELIG"],
            },
        },
    ).json()
    assert validate_result_dict(ref_resp) == []
    assert "R-ELIG" not in {r["chunk_id"] for r in ref_resp["results"]}


# ============================================================================
# 3. OPTIONAL OPENTELEMETRY ADAPTER TESTS
# ============================================================================


def _make_memory_tracer():
    provider = TracerProvider()
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider.get_tracer("test.c_retrieval"), exporter


def test_otel_adapter_exports_sanitized_spans_with_zero_query_or_chunk_text(kb, make_request):
    tracer, exporter = _make_memory_tracer()

    secret_query = "ULTRA_CONFIDENTIAL_SALARY_BANDS_BONUS_QUERY"
    with OtelTraceAdapter(tracer=tracer):
        res = retrieve(make_request(f"{secret_query} salary bands office hours", user="finn"), kb)
    assert res.status == "completed"
    returned_texts = [r.text for r in res.results]
    assert any("Salary bands" in t for t in returned_texts)

    spans = exporter.get_finished_spans()
    assert len(spans) == 1
    sp = spans[0]
    assert sp.name == "c_retrieval.retrieve"
    assert sp.status.status_code == StatusCode.OK

    attrs = dict(sp.attributes)
    assert attrs["retrieval.request_id"] == "req-1"
    assert attrs["retrieval.tenant_id"] == "acme"
    assert attrs["retrieval.status"] == "completed"
    assert attrs["retrieval.counts.returned"] == len(res.results)
    assert "retrieval.timings_ms.total_ms" in attrs

    # Strict zero-text check across the entire serialized span dump
    dumped = repr((sp.name, attrs, sp.events, sp.status.description))
    assert secret_query not in dumped
    assert "finn" not in dumped                # user_id is hashed (`user_hash`), never raw
    assert "finance" not in dumped             # subjects are hashed (`filter_hash`), never raw
    for chunk_text in returned_texts:
        assert chunk_text[:20] not in dumped

    # Uninstalled after exiting `with` block: subsequent calls emit no new spans
    retrieve(make_request("annual leave", user="alice"), kb)
    assert len(exporter.get_finished_spans()) == 1


def test_otel_adapter_marks_error_spans_without_leaking_text(chunks, make_request):
    tracer, exporter = _make_memory_tracer()
    broken_kb = MockKB(chunks, fail={"keyword", "vector"})

    adapter = OtelTraceAdapter(tracer=tracer).install()
    try:
        res = retrieve(make_request("SENSITIVE_FAILING_QUERY annual leave", user="alice"), broken_kb)
    finally:
        adapter.uninstall()

    assert res.status == "error" and res.error.code == "backend_failure"
    spans = exporter.get_finished_spans()
    assert len(spans) == 1
    sp = spans[0]
    assert sp.status.status_code == StatusCode.ERROR
    assert sp.status.description == "backend_failure"
    assert sp.attributes["retrieval.error_code"] == "backend_failure"
    assert "SENSITIVE_FAILING_QUERY" not in repr((dict(sp.attributes), sp.status.description))
