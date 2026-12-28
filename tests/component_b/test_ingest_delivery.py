"""Pure-Python workflow tests for `ingest_delivery()` without requiring PostgreSQL."""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

from component_b.contracts import BError, DocumentState, ErrorCode, IngestionManifest
from component_b.errors import BException

REPO_ROOT = Path(__file__).resolve().parents[2]
HANDOFF_DIR = REPO_ROOT / "component_a" / "contracts" / "handoff"
DELIVERY_NEW = HANDOFF_DIR / "delivery_new.json"
NOTICE_REJECTED = HANDOFF_DIR / "notice_rejected.json"
SAMPLE_COMPLETED = REPO_ROOT / "component_a" / "contracts" / "samples" / "completed.json"


def _load_ingest_module(monkeypatch):
    """Import `component_b.store.ingest` in a pure-Python venv without psycopg/numpy."""
    for mod_name in ("psycopg", "psycopg.types", "psycopg.types.json", "pgvector", "numpy"):
        if mod_name not in sys.modules:
            stub = types.ModuleType(mod_name)
            if mod_name == "psycopg.types.json":
                stub.Jsonb = lambda x: x
            if mod_name == "pgvector":
                stub.Vector = object
            monkeypatch.setitem(sys.modules, mod_name, stub)

    import importlib

    # Provide minimal stub for heavy embedder/store/telemetry package imports if absent
    if "component_b.telemetry" not in sys.modules:
        tel = types.ModuleType("component_b.telemetry")
        tel.span = lambda *a, **kw: None
        tel.log_call = lambda *a, **kw: None
        monkeypatch.setitem(sys.modules, "component_b.telemetry", tel)
    for pkg in (
        "component_b.embedder",
        "component_b.embedder.model",
        "component_b.metadata.enrich",
        "component_b.chunker",
        "component_b.store.cache",
        "component_b.store.db",
        "component_b.store.embedding_config",
        "component_b.store.writer",
    ):
        if pkg not in sys.modules:
            stub = types.ModuleType(pkg)
            for attr in (
                "EmbedderConfig",
                "EmbeddingCache",
                "EmbeddingModel",
                "EmbedStats",
                "embed_chunks",
                "named_model",
                "enrich",
                "build_origins",
                "chunk_sources",
                "PostgresEmbeddingCache",
                "connect",
                "default_dsn",
                "migrate",
                "COLUMN_CURRENT",
                "ActiveEmbedding",
                "write_targets",
                "check_generation",
                "WriteResult",
                "write_staging",
            ):
                setattr(stub, attr, type(attr, (), {}))
            monkeypatch.setitem(sys.modules, pkg, stub)

    mod = importlib.import_module("component_b.store.ingest")
    return mod


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_ingest_delivery_propagates_representation_id_and_builds_receipt(monkeypatch):
    mod = _load_ingest_module(monkeypatch)
    raw = _load_json(DELIVERY_NEW)
    manifest = IngestionManifest(trust_level="approved", doc_type="policy")

    calls = []

    def fake_ingest(record, man, dsn=None, **kwargs):
        calls.append((record, man, dsn, kwargs))
        return mod.IngestResult(
            document_id=record.document_id,
            document_version=record.document_version,
            state=DocumentState.ACTIVE,
            status="activated",
            generation_id="gen-1",
            chunks=3,
        )

    monkeypatch.setattr(mod, "ingest", fake_ingest)
    res = mod.ingest_delivery(raw, manifest, raise_errors=False)

    assert len(calls) == 1
    assert calls[0][3]["representation_id"] == raw["representation"]["representation_id"]
    assert res.delivery.representation_id == raw["representation"]["representation_id"]
    assert res.ingest_result.status == "activated"
    assert res.receipt == {
        "schema_version": "component-a.receipt/1",
        "representation_id": raw["representation"]["representation_id"],
        "tenant_id": "acme",
        "status": "activated",
        "error_code": None,
    }


@pytest.mark.parametrize(
    ("ingest_status", "error_code", "expected_receipt_status", "expected_err"),
    [
        ("replaced", None, "activated", None),
        ("duplicate", ErrorCode.B_DUPLICATE_VERSION, "duplicate", None),
        ("rejected", ErrorCode.B_INPUT_INVALID, "rejected", "B_INPUT_INVALID"),
        ("quarantined", ErrorCode.B_ACL_MISSING, "rejected", "B_ACL_MISSING"),
        ("failed", ErrorCode.B_BACKEND_UNAVAILABLE, "failed", "B_BACKEND_UNAVAILABLE"),
    ],
)
def test_ingest_delivery_maps_all_outcomes_accurately(
    monkeypatch, ingest_status, error_code, expected_receipt_status, expected_err
):
    mod = _load_ingest_module(monkeypatch)
    raw = _load_json(DELIVERY_NEW)
    manifest = IngestionManifest(trust_level="approved", doc_type="policy")

    err = (
        BError(
            error_code=error_code,
            message="test error",
            retryable=error_code is ErrorCode.B_BACKEND_UNAVAILABLE,
            stage="M4_writer",
            resulting_state=DocumentState.QUARANTINED if ingest_status == "quarantined" else None,
        )
        if error_code and ingest_status != "duplicate"
        else None
    )

    monkeypatch.setattr(
        mod,
        "ingest",
        lambda record, man, dsn=None, **kw: mod.IngestResult(
            document_id=record.document_id,
            document_version=record.document_version,
            state=None,
            status=ingest_status,
            code=error_code,
            error=err,
        ),
    )
    res = mod.ingest_delivery(raw, manifest, raise_errors=False)
    assert res.receipt is not None
    assert res.receipt["status"] == expected_receipt_status
    assert res.receipt["error_code"] == expected_err


def test_ingest_delivery_rejects_intake_notice_and_invalid_delivery_before_ingest(monkeypatch):
    mod = _load_ingest_module(monkeypatch)
    manifest = IngestionManifest(trust_level="approved", doc_type="policy")
    called = False

    def fail_if_called(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("ingest() must not be called")

    monkeypatch.setattr(mod, "ingest", fail_if_called)

    with pytest.raises(BException) as exc1:
        mod.ingest_delivery(_load_json(NOTICE_REJECTED), manifest)
    assert exc1.value.error.error_code is ErrorCode.B_UPSTREAM_INCOMPLETE
    assert not called

    bad = _load_json(DELIVERY_NEW)
    bad["representation"]["protected_digest"] = "sha256:" + "0" * 64
    with pytest.raises(BException) as exc2:
        mod.ingest_delivery(bad, manifest)
    assert exc2.value.error.error_code is ErrorCode.B_INPUT_INVALID
    assert not called


def test_ingest_delivery_backward_compatible_with_raw_normalized_document(monkeypatch):
    mod = _load_ingest_module(monkeypatch)
    raw = _load_json(SAMPLE_COMPLETED)
    manifest = IngestionManifest(trust_level="approved", doc_type="policy")
    seen = {}

    def fake_ingest(record, man, dsn=None, **kwargs):
        seen.update(kwargs)
        return mod.IngestResult(
            document_id=record.document_id,
            document_version=record.document_version,
            state=DocumentState.ACTIVE,
            status="activated",
        )

    monkeypatch.setattr(mod, "ingest", fake_ingest)
    res = mod.ingest_delivery(raw, manifest)
    assert seen["representation_id"] is None
    assert res.delivery.representation_id is None
    assert res.receipt is None
