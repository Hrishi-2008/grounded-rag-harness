"""Contract tests for B's own models, plus schema drift checks."""

from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from component_b.a_schema import NormalizedDocument
from component_b.contracts import (
    EXPORTED_MODELS,
    BError,
    BInputDocument,
    ChunkRecord,
    DocumentState,
    IngestionManifest,
    SearchContext,
    SearchRequest,
    SearchResponse,
    TrustLevel,
)
from tests.component_b.helpers import enriched_fixture, load_manifest

SCHEMAS = Path(__file__).resolve().parents[2] / "contracts" / "schemas"


def test_manifest_acl_is_optional_and_narrowing_only():
    m = IngestionManifest(trust_level="approved")
    assert m.access_control is None
    assert IngestionManifest(trust_level="approved", access_control=[]).access_control == []


def test_manifest_fixtures_validate():
    for path in sorted(
        (Path(__file__).parent / "fixtures" / "component_a").glob("*.manifest.json")
    ):
        IngestionManifest.model_validate_json(path.read_text(encoding="utf-8"))
    assert load_manifest("handbook_pdf.empty_acl").access_control == []


def test_unknown_trust_level_rejected_by_the_schema():
    with pytest.raises(ValidationError):
        IngestionManifest(trust_level="secret")


def test_enum_values():
    assert {s.value for s in DocumentState} == {
        "RECEIVED", "ENRICHED", "CHUNKED", "EMBEDDED", "STAGING", "ACTIVE",
        "SUPERSEDED", "DELETED", "QUARANTINED", "EMBED_FAILED", "INDEX_FAILED",
    }  # fmt: skip
    assert {t.value for t in TrustLevel} == {"approved", "draft", "external", "archived"}


def test_a_schema_is_imported_not_redefined():
    import component_b.contracts.document as document

    assert NormalizedDocument.__module__ == "component_b.upstream.a_contract.output"
    assert not hasattr(document, "NormalizedDocument")
    for name in ("Page", "Section", "Table", "Provenance"):
        assert not hasattr(document, name) or getattr(document, name).__module__.startswith(
            "component_b.upstream."
        )


@pytest.mark.parametrize("update", [{"security_status": "failed"}, {"redaction_status": "failed"}])
def test_input_document_accepts_only_passed_security(update):
    data = enriched_fixture("handbook_pdf").model_dump() | update
    with pytest.raises(ValidationError):
        BInputDocument.model_validate(data)


# --- examples from docs/component_b.md sections 6.3, 7 and 8 ---

CHUNK_RECORD = {
    "chunk_id": "c_9f2a1b7e44d0a6c3e1f8",
    "parent_id": "p_41ab09c2d7e5f6a8b3c1",
    "document_id": "DOC001",
    "document_version": "v3",
    "tenant_id": "acme",
    "text": "Employees are entitled to 24 days of annual leave per calendar year.",
    "context_header": "Leave Policy v3 > 4 Leave > 4.2 Annual Leave",
    "chunk_type": "text",
    "section_path": ["4 Leave", "4.2 Annual Leave"],
    "page_start": 4,
    "page_end": 4,
    "locator": {"kind": "page", "start": 4, "end": 4, "ref": None, "page_label": "4"},
    "char_start": 1203,
    "char_end": 1270,
    "ordinal": 2,
    "token_count": 15,
    "text_hash": "sha256:" + "ab" * 32,
    "metadata": {
        "doc_type": "policy",
        "title": "Leave Policy",
        "trust_level": "approved",
        "effective_date": "2026-01-01",
        "owner_department": "HR",
        "access_control": ["group:all_employees"],
        "acl_version": 1,
        "trace_id": "TRACE-74ab3dd037b4",
        "source_block_ids": ["p4-b2"],
    },
    "status": "ACTIVE",
    "is_latest": True,
    "embedding_version": "bge-small-en-v1.5@<rev>|norm=l2|prefix=v1",
    "chunker_version": "chunker-1.1.0",
    "generation_id": "9f2c41d0",
}

CONTEXT = {
    "tenant_id": "acme",
    "principals": ["user:ravi", "role:engineer", "group:engineering"],
    "request_id": "REQ-7f3a",
    "deadline_ms": 400,
}


def test_chunk_record_example_validates():
    chunk = ChunkRecord.model_validate(CHUNK_RECORD)
    assert chunk.metadata.effective_date == date(2026, 1, 1)
    assert chunk.embed_text.endswith(chunk.text)


def test_chunk_needs_a_page_or_a_locator():
    locator_only = CHUNK_RECORD | {"page_start": None, "page_end": None}
    assert ChunkRecord.model_validate(locator_only).page_start is None
    with pytest.raises(ValidationError, match="page or a locator"):
        ChunkRecord.model_validate(locator_only | {"locator": None})
    page_only = CHUNK_RECORD | {"locator": None}
    assert ChunkRecord.model_validate(page_only).page_start == 4


def test_chunk_pages_are_set_together_and_ordered():
    with pytest.raises(ValidationError):
        ChunkRecord.model_validate(CHUNK_RECORD | {"page_end": None})
    with pytest.raises(ValidationError):
        ChunkRecord.model_validate(CHUNK_RECORD | {"page_end": 3})


def test_chunk_metadata_requires_trace_id_acl_and_source_blocks():
    meta = CHUNK_RECORD["metadata"]
    bad_metas = (
        {k: v for k, v in meta.items() if k != "trace_id"},
        meta | {"access_control": []},
        meta | {"source_block_ids": []},
        {k: v for k, v in meta.items() if k != "source_block_ids"},
    )
    for bad in bad_metas:
        with pytest.raises(ValidationError):
            ChunkRecord.model_validate(CHUNK_RECORD | {"metadata": bad})


def test_search_request_example_validates():
    req = SearchRequest.model_validate(
        {
            "context": CONTEXT,
            "query_text": "annual leave entitlement",
            "k": 30,
            "filters": {
                "doc_type": ["policy"],
                "trust_level": ["approved"],
                "effective_on": "2026-12-17",
                "include_superseded": False,
            },
        }
    )
    assert req.filters.include_superseded is False


def test_search_context_requires_principals():
    with pytest.raises(ValidationError):
        SearchContext.model_validate(CONTEXT | {"principals": []})


def test_filters_cannot_widen_access():
    with pytest.raises(ValidationError):
        SearchRequest.model_validate(
            {"context": CONTEXT, "query_text": "x", "filters": {"access_control": ["group:hr"]}}
        )


def test_search_response_hides_acl_count():
    resp = SearchResponse.model_validate(
        {
            "request_id": "REQ-7f3a",
            "search_type": "keyword",
            "index_version": "bge-small-en-v1.5@<rev>|bm25-v1|gen:none",
            "embedding_version": "bge-small-en-v1.5@<rev>",
            "results": [{"rank": 1, "score": 12.84, "chunk": CHUNK_RECORD}],
            "returned": 1,
            "filtered_out_by_acl": None,
            "took_ms": 23,
            "status": "ok",
        }
    )
    assert resp.filtered_out_by_acl is None
    with pytest.raises(ValidationError):
        SearchResponse.model_validate(resp.model_dump() | {"filtered_out_by_acl": 3})


@pytest.mark.parametrize(
    "code", ["B_ACL_MISSING", "B_SECURITY_NOT_PASSED", "B_UPSTREAM_INCOMPLETE"]
)
def test_berror_validates(code):
    err = BError.model_validate(
        {
            "error_code": code,
            "message": "m",
            "retryable": False,
            "document_id": "DOC001",
            "document_version": "v3",
            "stage": "A_adapter",
            "request_id": "ING-55c1",
            "resulting_state": "QUARANTINED",
        }
    )
    assert err.resulting_state is DocumentState.QUARANTINED


@pytest.mark.parametrize("model", EXPORTED_MODELS, ids=lambda m: m.__name__)
def test_exported_schema_is_up_to_date(model):
    from scripts.export_schemas import render

    path = SCHEMAS / f"{model.__name__}.schema.json"
    assert path.exists(), "run scripts/export_schemas.py"
    assert path.read_text(encoding="utf-8") == render(model)


def test_no_stale_schema_files():
    expected = {f"{m.__name__}.schema.json" for m in EXPORTED_MODELS}
    assert {p.name for p in SCHEMAS.glob("*.schema.json")} == expected
