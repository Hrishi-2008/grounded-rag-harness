"""Pure-Python tests for Component A v1.1/v1.2 Delivery & Receipt handling in Component B."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from component_b.adapters import (
    build_receipt,
    from_component_a,
    load_component_a,
    load_delivery,
    receipt_from_ingest,
)
from component_b.adapters.component_a import resolve_access_control
from component_b.chunker import build_origins
from component_b.chunker.config import CHUNKER_VERSION
from component_b.chunker.origin import TextSource, exact_digest
from component_b.contracts import (
    PRINCIPAL_PATTERN,
    BError,
    ChildChunk,
    ChunkMetadata,
    ChunkType,
    DocumentState,
    EnrichedDocument,
    ErrorCode,
    IngestionManifest,
    SearchContext,
)
from component_b.errors import BException
from component_b.generation import build_generation

REPO_ROOT = Path(__file__).resolve().parents[2]
HANDOFF_DIR = REPO_ROOT / "component_a" / "contracts" / "handoff"
DELIVERY_NEW = HANDOFF_DIR / "delivery_new.json"
DELIVERY_ACCESS_CHANGED = HANDOFF_DIR / "delivery_access_changed.json"
DELIVERY_CSV = HANDOFF_DIR / "delivery_csv.json"
RECEIPT_ACTIVATED = HANDOFF_DIR / "receipt_activated.json"
SAMPLE_COMPLETED = REPO_ROOT / "component_a" / "contracts" / "samples" / "completed.json"


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "fixture_path",
    [DELIVERY_NEW, DELIVERY_ACCESS_CHANGED, DELIVERY_CSV],
    ids=["new", "access_changed", "csv"],
)
def test_all_real_delivery_fixtures_accepted(fixture_path: Path) -> None:
    raw = _load_json(fixture_path)
    loaded = load_delivery(raw)
    assert loaded.representation_id == raw["representation"]["representation_id"]
    assert loaded.representation is not None
    assert loaded.representation["protected_digest"] == raw["representation"]["protected_digest"]
    assert loaded.document.document_id == raw["document"]["document_id"]
    assert loaded.document.document_version == raw["document"]["document_version"]
    assert loaded.document.tenant_id == raw["document"]["tenant_id"]

    # JSON str path and load_component_a unwrap identically
    loaded_str = load_delivery(fixture_path.read_text(encoding="utf-8"))
    assert loaded_str.representation_id == loaded.representation_id
    assert load_component_a(raw).document_id == loaded.document.document_id


@pytest.mark.parametrize(
    "notice_name",
    [
        "notice_duplicate.json",
        "notice_failed.json",
        "notice_held.json",
        "notice_quarantined.json",
        "notice_rejected.json",
    ],
)
def test_all_intake_notices_rejected_and_never_indexed(notice_name: str) -> None:
    notice = _load_json(HANDOFF_DIR / notice_name)
    with pytest.raises(BException) as exc_info:
        load_delivery(notice)
    assert exc_info.value.error.error_code is ErrorCode.B_UPSTREAM_INCOMPLETE


def test_missing_document_and_extra_keys_rejected() -> None:
    raw = _load_json(DELIVERY_NEW)
    del raw["document"]
    with pytest.raises(BException) as exc_info:
        load_delivery(raw)
    assert exc_info.value.error.error_code is ErrorCode.B_INPUT_INVALID

    extra = _load_json(DELIVERY_NEW)
    extra["unexpected"] = True
    with pytest.raises(BException) as exc_info:
        load_delivery(extra)
    assert exc_info.value.error.error_code is ErrorCode.B_INPUT_INVALID


def test_invalid_delivery_schema_version_rejected() -> None:
    raw = _load_json(DELIVERY_NEW)
    raw["schema_version"] = "component-a.delivery/99"
    with pytest.raises(BException) as exc_info:
        load_delivery(raw)
    assert exc_info.value.error.error_code is ErrorCode.B_INPUT_INVALID


def test_missing_or_invalid_representation_rejected() -> None:
    no_rep = _load_json(DELIVERY_NEW)
    del no_rep["representation"]
    with pytest.raises(BException) as exc_info:
        load_delivery(no_rep)
    assert exc_info.value.error.error_code is ErrorCode.B_INPUT_INVALID

    bad_rep_id = _load_json(DELIVERY_NEW)
    bad_rep_id["representation"]["representation_id"] = "not-a-valid-rep-id"
    with pytest.raises(BException) as exc_info:
        load_delivery(bad_rep_id)
    assert exc_info.value.error.error_code is ErrorCode.B_INPUT_INVALID

    bad_gen = _load_json(DELIVERY_NEW)
    bad_gen["representation"]["generation"] = 2
    with pytest.raises(BException) as exc_info:
        load_delivery(bad_gen)
    assert exc_info.value.error.error_code is ErrorCode.B_INPUT_INVALID

    bad_hash = _load_json(DELIVERY_NEW)
    bad_hash["representation"]["protected_digest"] = "not-a-sha256"
    with pytest.raises(BException) as exc_info:
        load_delivery(bad_hash)
    assert exc_info.value.error.error_code is ErrorCode.B_INPUT_INVALID


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("document_id", "OTHER_DOC"),
        ("tenant_id", "OTHER_TENANT"),
        ("protected_digest", "sha256:" + "0" * 64),
        ("access_digest", "sha256:" + "f" * 64),
        ("policy_version", "sec-v99|redact-v99"),
        ("extractor_version", "component-a/0.0.1"),
        ("lineage_ref", "other-source:other-ref"),
        ("warning_codes", ["OCR_FALLBACK"]),
        ("merged_cell_tables", ["missing-table"]),
    ],
)
def test_delivery_binding_mismatch_rejected(field: str, value: object) -> None:
    raw = _load_json(DELIVERY_NEW)
    raw["representation"][field] = value
    with pytest.raises(BException) as exc_info:
        load_delivery(raw)
    assert exc_info.value.error.error_code is ErrorCode.B_INPUT_INVALID


def test_build_receipt_and_receipt_from_ingest() -> None:
    expected = _load_json(RECEIPT_ACTIVATED)
    rep_id = expected["representation_id"]
    assert build_receipt(rep_id, expected["tenant_id"], "activated") == expected

    # B's internal 'replaced' maps to 'activated'; 'quarantined' maps to 'rejected'.
    assert build_receipt(rep_id, "acme", "replaced")["status"] == "activated"
    assert (
        build_receipt(rep_id, "acme", "quarantined", error_code="B_ACL_MISSING")["status"]
        == "rejected"
    )

    err = BError(
        error_code=ErrorCode.B_ACL_MISSING,
        message="missing acl",
        retryable=False,
        stage="A_adapter",
        resulting_state=DocumentState.QUARANTINED,
    )
    quarantined = SimpleNamespace(status="quarantined", error=err, code=ErrorCode.B_ACL_MISSING)
    q_receipt = receipt_from_ingest(rep_id, "acme", quarantined)
    assert q_receipt == {
        "schema_version": "component-a.receipt/1",
        "representation_id": rep_id,
        "tenant_id": "acme",
        "status": "rejected",
        "error_code": "B_ACL_MISSING",
    }

    dup = SimpleNamespace(status="duplicate", error=None, code=ErrorCode.B_DUPLICATE_VERSION)
    assert receipt_from_ingest(rep_id, "acme", dup)["error_code"] is None

    failed = SimpleNamespace(
        status="failed",
        error=BError(
            error_code=ErrorCode.B_BACKEND_UNAVAILABLE,
            message="db down",
            retryable=True,
            stage="M4_writer",
        ),
        code=None,
    )
    f_receipt = receipt_from_ingest(rep_id, "acme", failed)
    assert f_receipt["status"] == "failed"
    assert f_receipt["error_code"] == "B_BACKEND_UNAVAILABLE"

    with pytest.raises(BException):
        build_receipt("bad-id", "acme", "activated")
    with pytest.raises(BException):
        build_receipt(rep_id, "acme", "unknown_status")
    with pytest.raises(BException):
        build_receipt(rep_id, "acme", "failed", error_code="lowercase-bad")


def test_raw_normalized_document_backward_compatibility() -> None:
    raw = _load_json(SAMPLE_COMPLETED)
    loaded = load_delivery(copy.deepcopy(raw))
    assert loaded.representation_id is None
    assert loaded.representation is None
    assert loaded.document.document_id == raw["document_id"]
    assert load_component_a(raw).document_id == raw["document_id"]


def test_representation_id_and_digest_distinction_end_to_end_pure_python() -> None:
    raw = _load_json(DELIVERY_NEW)
    loaded = load_delivery(raw)
    manifest = IngestionManifest(
        trust_level="approved",
        owner_department="HR",
        doc_type="policy",
    )
    b_doc = from_component_a(loaded.document, manifest)
    assert b_doc.access_control == ["group:all-employees"]

    gen = build_generation(
        b_doc,
        doc_type="policy",
        chunker_version=CHUNKER_VERSION,
        embedding_version="test-emb-v1",
        representation_id=loaded.representation_id,
    )
    data = b_doc.model_dump()
    data.update(
        doc_type="policy",
        title=b_doc.title or b_doc.document_id,
        page_count=len(b_doc.pages),
        section_count=len(b_doc.sections),
        flags=[],
        generation=gen,
    )
    enriched = EnrichedDocument.model_validate(data)
    assert enriched.generation.representation_id == loaded.representation_id

    page = enriched.pages[0]
    block = page.blocks[0]
    child = ChildChunk(
        chunk_id="chunk-test-1",
        parent_id="parent-test-1",
        document_id=enriched.document_id,
        document_version=enriched.document_version,
        tenant_id=enriched.tenant_id,
        text=block.text,
        context_header=f"{enriched.title} > {' > '.join(block.heading_path)}",
        chunk_type=ChunkType.TEXT,
        section_path=list(block.heading_path),
        page_start=page.page_number,
        page_end=page.page_number,
        locator=block.locator,
        char_start=block.char_start,
        char_end=block.char_end,
        ordinal=0,
        token_count=max(1, len(block.text.split())),
        text_hash=exact_digest(block.text),
        metadata=ChunkMetadata(
            doc_type=enriched.doc_type,
            title=enriched.title,
            trust_level=enriched.trust_level,
            effective_date=enriched.effective_date,
            owner_department=enriched.owner_department,
            access_control=enriched.access_control,
            acl_version=1,
            trace_id=enriched.trace_id,
            source_block_ids=[block.block_id],
        ),
        chunker_version=CHUNKER_VERSION,
    )
    origins = build_origins(
        enriched,
        [child],
        {child.chunk_id: TextSource(page_index=page.page_index, start=block.char_start, end=block.char_end)},
    )
    assert len(origins) == 1
    origin = origins[0]
    assert origin.representation_id == loaded.representation_id
    assert origin.generation_id == enriched.generation.generation_id
    # A's protected_digest (canonical JSON of NormalizedDocument) != B's exact_digest (chunk UTF-8)
    assert origin.exact_digest != loaded.representation["protected_digest"]
    assert origin.exact_digest == exact_digest(child.text)
    assert origin.source_block_ids == [block.block_id]


def test_acl_prefixing_and_search_context_contract() -> None:
    raw = _load_json(DELIVERY_NEW)
    doc = load_component_a(raw)
    manifest = IngestionManifest(trust_level="approved")
    assert resolve_access_control(doc, manifest) == ["group:all-employees"]

    # Already-prefixed group is not double-prefixed.
    prefixed = copy.deepcopy(raw)
    prefixed["document"]["access_context"]["allowed_groups"] = ["group:hr"]
    assert resolve_access_control(load_component_a(prefixed["document"]), manifest) == [
        "group:hr"
    ]

    # Empty ACL fails closed (QUARANTINED).
    empty_acl = copy.deepcopy(raw)
    empty_acl["document"]["access_context"]["allowed_groups"] = []
    with pytest.raises(BException) as exc_info:
        resolve_access_control(load_component_a(empty_acl["document"]), manifest)
    assert exc_info.value.error.error_code is ErrorCode.B_ACL_MISSING
    assert exc_info.value.error.resulting_state is DocumentState.QUARANTINED

    # SearchContext enforces strict extra="forbid" and canonical principal pattern.
    ctx = SearchContext(
        tenant_id="acme",
        principals=["group:all-employees", "user:alice", "role:admin"],
        request_id="req-1",
        deadline_ms=1000,
        trace_id="trace-1",
    )
    pattern = re.compile(PRINCIPAL_PATTERN)
    assert all(pattern.fullmatch(p) for p in ctx.principals)
    assert not pattern.fullmatch("all-employees")
    with pytest.raises(ValidationError):
        SearchContext(
            tenant_id="acme",
            principals=["group:all-employees"],
            request_id="req-1",
            deadline_ms=1000,
            unexpected="nope",
        )
