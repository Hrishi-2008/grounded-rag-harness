"""Adapter: Component A's NormalizedDocument + manifest -> BInputDocument.

Rules are in docs/component_b.md, "Integration with Component A". Pure Python, no ML.
"""

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from component_b.a_schema import Location, NormalizedDocument
from component_b.config import DEFAULT_ADAPTER_CONFIG, AdapterConfig
from component_b.contracts import (
    BInputDocument,
    DocumentState,
    ErrorCode,
    IngestionManifest,
    InputBlock,
    InputPage,
    InputSection,
    InputTable,
    Locator,
    RowSource,
    TrustLevel,
)
from component_b.errors import raise_b

STAGE = "A_adapter"
BLOCK_JOIN = "\n\n"  # A's rule: page.text == "\n\n".join(block.text for block in page.blocks)
DELIVERY_SCHEMA_VERSION = "component-a.delivery/1"
REPRESENTATION_SCHEMA_VERSION = "component-a.representation/1"
NOTICE_SCHEMA_VERSION = "component-a.notice/1"
RECEIPT_SCHEMA_VERSION = "component-a.receipt/1"
_REPRESENTATION_ID_RE = re.compile(r"^rep-[0-9a-f]{32}$")
_SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_RECEIPT_ERROR_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_RECEIPT_STATUSES = frozenset({"activated", "duplicate", "rejected", "failed"})
_DELIVERY_KEYS = frozenset({"schema_version", "representation", "document"})
_REPRESENTATION_ACTIONS = frozenset({"new", "revision", "reprocess"})
_DELIVERY_BOUND_FIELDS = (
    "tenant_id",
    "document_id",
    "document_version",
    "ingestion_id",
    "content_hash",
    "processing_status",
)


def _canonical_digest(value: Any) -> str:
    """Matches Component A's canonical JSON SHA-256 digest (sorted keys, compact, UTF-8)."""
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )
    return "sha256:" + hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class LoadedDelivery:
    """Validated Component A handoff unpacked for Component B's ingestion pipeline."""

    document: NormalizedDocument
    representation_id: str | None = None
    representation: dict[str, Any] | None = None


def _parse_json_dict(payload: str | bytes | dict[str, Any]) -> Any:
    return json.loads(payload) if isinstance(payload, str | bytes) else payload


def _validate_normalized_document(data: Any) -> NormalizedDocument:
    if isinstance(data, dict) and "error_code" in data and "pages" not in data:
        raise_b(
            ErrorCode.B_UPSTREAM_INCOMPLETE,
            f"A sent an outcome record ({data.get('error_code')}), not a NormalizedDocument.",
            stage=STAGE,
            document_id=data.get("document_id"),
            document_version=data.get("document_version"),
        )
    try:
        return NormalizedDocument.model_validate(data)
    except ValidationError as err:
        # Locations and error types only: messages and inputs may contain document text.
        where = sorted({".".join(str(p) for p in e["loc"][:3]) for e in err.errors()})[:10]
        raise_b(
            ErrorCode.B_INPUT_INVALID,
            f"Record fails A's NormalizedDocument contract at: {', '.join(where)}.",
            stage=STAGE,
        )


def _validate_representation(rep: Any) -> tuple[str, dict[str, Any]]:
    if not isinstance(rep, dict):
        raise_b(
            ErrorCode.B_INPUT_INVALID,
            "Delivery wrapper is missing a valid 'representation' object.",
            stage=STAGE,
        )
    if rep.get("schema_version") != REPRESENTATION_SCHEMA_VERSION:
        raise_b(
            ErrorCode.B_INPUT_INVALID,
            f"Unsupported representation schema_version {rep.get('schema_version')!r}.",
            stage=STAGE,
        )
    rep_id = rep.get("representation_id")
    if not isinstance(rep_id, str) or not _REPRESENTATION_ID_RE.fullmatch(rep_id):
        raise_b(
            ErrorCode.B_INPUT_INVALID,
            "Representation is missing a valid 'representation_id'.",
            stage=STAGE,
        )
    for hash_field in ("content_hash", "protected_digest", "access_digest"):
        val = rep.get(hash_field)
        if not isinstance(val, str) or not _SHA256_RE.fullmatch(val):
            raise_b(
                ErrorCode.B_INPUT_INVALID,
                f"Representation has invalid '{hash_field}' SHA-256 digest.",
                stage=STAGE,
            )
    for field_name in (
        "tenant_id",
        "document_id",
        "document_version",
        "ingestion_id",
        "policy_version",
        "extractor_version",
        "lineage_ref",
        "released_at",
    ):
        val = rep.get(field_name)
        if not isinstance(val, str) or not val.strip():
            raise_b(
                ErrorCode.B_INPUT_INVALID,
                f"Representation is missing non-empty '{field_name}'.",
                stage=STAGE,
            )
    gen = rep.get("generation")
    action = rep.get("representation_action")
    supersedes = rep.get("supersedes")
    if isinstance(gen, bool) or not isinstance(gen, int) or gen < 1:
        raise_b(
            ErrorCode.B_INPUT_INVALID,
            "Representation 'generation' must be an integer >= 1.",
            stage=STAGE,
        )
    if action not in _REPRESENTATION_ACTIONS:
        raise_b(
            ErrorCode.B_INPUT_INVALID,
            f"Unsupported representation_action {action!r}.",
            stage=STAGE,
        )
    if supersedes is not None and (
        not isinstance(supersedes, str) or not _REPRESENTATION_ID_RE.fullmatch(supersedes)
    ):
        raise_b(
            ErrorCode.B_INPUT_INVALID,
            "Representation 'supersedes' must be a valid representation_id or null.",
            stage=STAGE,
        )
    is_first = gen == 1
    if is_first != (supersedes is None) or is_first != (action == "new"):
        raise_b(
            ErrorCode.B_INPUT_INVALID,
            "Representation generation 1 must have action 'new' and null 'supersedes'.",
            stage=STAGE,
        )
    if supersedes == rep_id:
        raise_b(
            ErrorCode.B_INPUT_INVALID,
            "Representation cannot supersede itself.",
            stage=STAGE,
        )
    return rep_id, dict(rep)


def _check_delivery_binding(rep: dict[str, Any], doc: NormalizedDocument) -> None:
    """Verify every binding rule from Component A's ``Delivery`` contract."""
    mismatched = [f for f in _DELIVERY_BOUND_FIELDS if rep.get(f) != getattr(doc, f)]
    p = doc.provenance
    computed = {
        "protected_digest": _canonical_digest(doc.model_dump(mode="json")),
        "access_digest": _canonical_digest(doc.access_context),
        "policy_version": f"{p.security_policy_version}|{p.redaction_policy_version}",
        "extractor_version": p.pipeline_version,
        "lineage_ref": f"{p.source_id}:{p.source_ref}",
        "warning_codes": sorted({w.code.value for w in doc.warnings}),
    }
    for name, expected in computed.items():
        if rep.get(name) != expected:
            mismatched.append(name)
    merged_tables = rep.get("merged_cell_tables", [])
    if not isinstance(merged_tables, list) or not all(isinstance(t, str) for t in merged_tables):
        mismatched.append("merged_cell_tables")
    else:
        doc_tables = {t.table_id for t in doc.tables}
        if not set(merged_tables).issubset(doc_tables):
            mismatched.append("merged_cell_tables")
    if mismatched:
        raise_b(
            ErrorCode.B_INPUT_INVALID,
            f"Delivery representation does not match document at: {', '.join(mismatched)}.",
            stage=STAGE,
            document_id=doc.document_id,
            document_version=doc.document_version,
        )


def load_delivery(payload: str | bytes | dict[str, Any]) -> LoadedDelivery:
    """Validate and unwrap a Component A ``component-a.delivery/1`` envelope.

    For unambiguous backward compatibility, raw ``NormalizedDocument`` v1.0
    payloads are also accepted and returned with ``representation_id=None``.
    """
    data = _parse_json_dict(payload)
    if not isinstance(data, dict):
        raise_b(
            ErrorCode.B_INPUT_INVALID,
            "Expected a JSON object from Component A.",
            stage=STAGE,
        )

    schema_version = data.get("schema_version")
    if schema_version == NOTICE_SCHEMA_VERSION:
        raise_b(
            ErrorCode.B_UPSTREAM_INCOMPLETE,
            f"A sent an intake notice ({data.get('status')}), not a Delivery.",
            stage=STAGE,
            document_id=data.get("document_id"),
            document_version=data.get("document_version"),
        )

    if schema_version == DELIVERY_SCHEMA_VERSION:
        extra_keys = sorted(set(data) - _DELIVERY_KEYS)
        if extra_keys:
            raise_b(
                ErrorCode.B_INPUT_INVALID,
                f"Delivery wrapper contains unexpected keys: {', '.join(extra_keys)}.",
                stage=STAGE,
            )
        rep_id, rep = _validate_representation(data.get("representation"))
        raw_doc = data.get("document")
        if not isinstance(raw_doc, dict):
            raise_b(
                ErrorCode.B_INPUT_INVALID,
                "Delivery wrapper is missing a valid 'document' object.",
                stage=STAGE,
                document_id=rep.get("document_id"),
                document_version=rep.get("document_version"),
            )
        doc = _validate_normalized_document(raw_doc)
        _check_delivery_binding(rep, doc)
        return LoadedDelivery(document=doc, representation_id=rep_id, representation=rep)

    if isinstance(schema_version, str) and schema_version.startswith("component-a.delivery/"):
        raise_b(
            ErrorCode.B_INPUT_INVALID,
            f"Unsupported Delivery schema_version {schema_version!r}.",
            stage=STAGE,
        )

    # Backward-compatible path for raw NormalizedDocument v1.0 payloads.
    doc = _validate_normalized_document(data)
    return LoadedDelivery(document=doc, representation_id=None, representation=None)


def load_component_a(payload: str | bytes | dict[str, Any]) -> NormalizedDocument:
    """Parse a JSON record or Delivery wrapper from A into a NormalizedDocument."""
    return load_delivery(payload).document


def build_receipt(
    representation_id: str,
    tenant_id: str,
    status: str,
    *,
    error_code: str | None = None,
) -> dict[str, Any]:
    """Build a Component A ``component-a.receipt/1`` acknowledgement dict."""
    if not isinstance(representation_id, str) or not _REPRESENTATION_ID_RE.fullmatch(representation_id):
        raise_b(
            ErrorCode.B_INPUT_INVALID,
            "Receipt requires a valid 'representation_id'.",
            stage=STAGE,
        )
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise_b(
            ErrorCode.B_INPUT_INVALID,
            "Receipt requires a non-empty 'tenant_id'.",
            stage=STAGE,
        )
    status_map = {"replaced": "activated", "quarantined": "rejected"}
    normalized_status = status_map.get(status, status)
    if normalized_status not in _RECEIPT_STATUSES:
        raise_b(
            ErrorCode.B_INPUT_INVALID,
            f"Unsupported receipt status {status!r}.",
            stage=STAGE,
        )
    if error_code is not None and (
        not isinstance(error_code, str) or not _RECEIPT_ERROR_CODE_RE.fullmatch(error_code)
    ):
        raise_b(
            ErrorCode.B_INPUT_INVALID,
            f"Invalid receipt error_code {error_code!r}.",
            stage=STAGE,
        )
    return {
        "schema_version": RECEIPT_SCHEMA_VERSION,
        "representation_id": representation_id,
        "tenant_id": tenant_id,
        "status": normalized_status,
        "error_code": error_code,
    }


def receipt_from_ingest(
    representation_id: str,
    tenant_id: str,
    result: Any,
) -> dict[str, Any]:
    """Build a ``component-a.receipt/1`` dict directly from a B ``IngestResult``."""
    status = getattr(result, "status", None)
    error = getattr(result, "error", None)
    code = getattr(error, "error_code", None) if error is not None else getattr(result, "code", None)
    err_str = str(code) if code is not None else None
    if status == "duplicate":
        # Component A receipts use error_code only for failures/rejections.
        err_str = None
    return build_receipt(
        representation_id=representation_id,
        tenant_id=tenant_id,
        status=status,
        error_code=err_str,
    )


def _locator(loc: Location, page_label: str | None) -> Locator:
    return Locator(kind=loc.kind, start=loc.start, end=loc.end, ref=loc.ref, page_label=page_label)


def resolve_access_control(record: NormalizedDocument, manifest: IngestionManifest) -> list[str]:
    """A's allowed_groups as "group:<name>", intersected with the manifest list if it gives one.
    Deny by default: an empty result is B_ACL_MISSING."""
    groups = (record.access_context or {}).get("allowed_groups")
    allowed: set[str] = set()
    if isinstance(groups, list):
        for g in groups:
            if isinstance(g, str) and g.strip():
                g = g.strip()
                allowed.add(g if g.startswith("group:") else f"group:{g}")
    if manifest.access_control is not None:
        narrowed = {a.strip() for a in manifest.access_control if isinstance(a, str) and a.strip()}
        allowed &= narrowed
    if not allowed:
        raise_b(
            ErrorCode.B_ACL_MISSING,
            f"Document {record.document_id} {record.document_version} has no readable principal "
            "after combining A's allowed_groups with the manifest.",
            stage=STAGE,
            document_id=record.document_id,
            document_version=record.document_version,
            resulting_state=DocumentState.QUARANTINED,
        )
    return sorted(allowed)


def _merge_continued_tables(tables: list[InputTable], pages: list[InputPage]) -> list[InputTable]:
    """A reports a table once per page. A table that carries on at the top of the next page
    (docs edge case "table that spans two pages") becomes ONE table with page_number..page_end.

    Deterministic rule, all must hold: PDF pages; the next page; same header row and heading
    path; no caption on the continuation; the first table's block is the last block on its page
    and the continuation's block is the first block on its page.
    """
    position: dict[str, tuple[int, int, int]] = {}  # table_id -> (page_index, block_idx, n_blocks)
    for page in pages:
        for j, block in enumerate(page.blocks):
            if block.table_id:
                position.setdefault(block.table_id, (page.page_index, j, len(page.blocks)))

    merged: list[InputTable] = []
    for t in tables:
        prev = merged[-1] if merged else None
        if prev is not None and _continues(prev, t, position):
            ids = prev.table_ids or [prev.table_id]
            row_pages = prev.row_pages or [prev.page_number] * len(prev.rows)
            end = t.page_number
            sources = prev.row_sources or _row_sources(prev)
            locator = prev.locator
            if locator.kind == "page":
                locator = locator.model_copy(update={"end": end})
            merged[-1] = prev.model_copy(
                update={
                    "rows": [*prev.rows, *t.rows],
                    "row_pages": [*row_pages, *([end] * len(t.rows))],
                    "table_ids": [*ids, t.table_id],
                    "row_sources": [*sources, *_row_sources(t)],
                    "page_end": end,
                    "locator": locator,
                }
            )
        else:
            merged.append(t)
    return merged


def _row_sources(t: InputTable) -> list[RowSource]:
    """Each row of one of A's own tables, before any merge."""
    return [
        RowSource(table_id=t.table_id, row_index=i, page_number=t.page_number, locator=t.locator)
        for i in range(len(t.rows))
    ]


def _continues(prev: InputTable, t: InputTable, position: dict[str, tuple[int, int, int]]) -> bool:
    last_id = (prev.table_ids or [prev.table_id])[-1]
    if prev.page_number is None or t.page_number is None:
        return False
    if t.page_number != (prev.page_end or prev.page_number) + 1:
        return False
    if prev.header_row != t.header_row or prev.heading_path != t.heading_path or t.caption:
        return False
    a, b = position.get(last_id), position.get(t.table_id)
    return bool(a and b and a[1] == a[2] - 1 and b[1] == 0)


def from_component_a(
    record: NormalizedDocument,
    manifest: IngestionManifest,
    config: AdapterConfig = DEFAULT_ADAPTER_CONFIG,
) -> BInputDocument:
    ids = {"document_id": record.document_id, "document_version": record.document_version}

    # a. Only releasable records.
    status_ok = record.processing_status == "completed" or (
        config.accept_partial and record.processing_status == "partial"
    )
    if not status_ok:
        raise_b(
            ErrorCode.B_UPSTREAM_INCOMPLETE,
            f"A's processing_status is '{record.processing_status}'.",
            stage=STAGE,
            **ids,
        )
    if record.security_status != "passed" or record.redaction_status == "failed":
        raise_b(
            ErrorCode.B_SECURITY_NOT_PASSED,
            f"A's security_status is '{record.security_status}' and redaction_status is "
            f"'{record.redaction_status}'.",
            stage=STAGE,
            **ids,
        )

    # The manifest must describe the same document and tenant (A is the source of truth).
    if manifest.document_id is not None and manifest.document_id != record.document_id:
        raise_b(
            ErrorCode.B_INPUT_INVALID,
            f"Manifest is for {manifest.document_id}, A's record is {record.document_id}.",
            stage=STAGE,
            **ids,
        )
    if manifest.tenant_id is not None and manifest.tenant_id != record.tenant_id:
        raise_b(
            ErrorCode.B_INPUT_INVALID,
            "Manifest tenant_id differs from A's tenant_id.",
            stage=STAGE,
            **ids,
        )

    # f. ACL (deny by default), then trust level.
    access_control = resolve_access_control(record, manifest)
    try:
        trust_level = TrustLevel(manifest.trust_level)
    except ValueError:
        raise_b(
            ErrorCode.B_METADATA_INVALID,
            f"Unknown trust_level {manifest.trust_level!r}.",
            stage=STAGE,
            resulting_state=DocumentState.QUARANTINED,
            **ids,
        )

    # b, c, d, e. Offsets, sections, locators, table blocks.
    pages: list[InputPage] = []
    sections: list[InputSection] = []
    table_page: dict[str, int] = {}
    for page_index, page in enumerate(record.pages):
        page_loc = _locator(page.location, page.page_label)
        blocks: list[InputBlock] = []
        pos = 0
        for block in page.blocks:
            start, end = pos, pos + len(block.text)
            if page.text[start:end] != block.text or (
                end < len(page.text) and page.text[end : end + len(BLOCK_JOIN)] != BLOCK_JOIN
            ):
                raise_b(
                    ErrorCode.B_INPUT_INVALID,
                    f"Block {block.block_id} does not sit at [{start}:{end}] of its page text.",
                    stage=STAGE,
                    **ids,
                )
            pos = end + len(BLOCK_JOIN)
            if page.page_number is not None or block.location is None:
                locator = page_loc
            else:
                locator = _locator(block.location, page.page_label)
            if block.table_id:
                table_page.setdefault(block.table_id, page_index)
            ib = InputBlock(
                block_id=block.block_id,
                type=block.type,
                text=block.text,
                heading_path=list(block.heading_path),
                level=block.level,
                table_id=block.table_id,
                page_index=page_index,
                page_number=page.page_number,
                locator=locator,
                char_start=start,
                char_end=end,
                skip_for_text=block.type == "table",
            )
            blocks.append(ib)
            if block.type == "heading":
                sections.append(
                    InputSection(
                        title=block.text,
                        level=block.level,
                        heading_path=list(block.heading_path),
                        page_index=page_index,
                        page_number=page.page_number,
                        locator=locator,
                        char_start=start,
                        block_id=block.block_id,
                    )
                )
        pages.append(
            InputPage(
                page_index=page_index,
                page_number=page.page_number,
                page_label=page.page_label,
                status=page.status,
                extraction_method=page.extraction_method,
                locator=page_loc,
                text=page.text,
                blocks=blocks,
            )
        )

    tables = [
        InputTable(
            table_id=t.table_id,
            page_index=table_page.get(t.table_id),
            page_number=t.page_number,
            locator=_locator(
                t.location,
                record.pages[table_page[t.table_id]].page_label
                if t.table_id in table_page
                else None,
            ),
            heading_path=list(t.heading_path),
            caption=t.caption,
            header_row=list(t.headers),
            rows=[list(r) for r in t.rows],
        )
        for t in record.tables
    ]

    tables = _merge_continued_tables(tables, pages)

    return BInputDocument(
        trace_id=record.trace_id,
        ingestion_id=record.ingestion_id,
        tenant_id=record.tenant_id,
        document_id=record.document_id,
        document_version=record.document_version,
        content_hash=record.content_hash,
        title=record.title,
        language=record.language,
        source_type=record.source_type,
        processing_status=record.processing_status,
        security_status=record.security_status,
        redaction_status=record.redaction_status,
        failed_pages=list(record.failed_pages),
        provenance=record.provenance,
        warnings=list(record.warnings),
        errors=list(record.errors),
        pages=pages,
        sections=sections,
        tables=tables,
        doc_type=manifest.doc_type,
        trust_level=trust_level,
        effective_date=manifest.effective_date,
        owner_department=manifest.owner_department,
        supersedes=manifest.supersedes,
        access_control=access_control,
    )
