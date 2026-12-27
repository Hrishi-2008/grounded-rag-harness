"""Adapter: Component A's NormalizedDocument + manifest -> BInputDocument.

Rules are in docs/component_b.md, "Integration with Component A". Pure Python, no ML.
"""

import json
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


def load_component_a(payload: str | bytes | dict[str, Any]) -> NormalizedDocument:
    """Parse a JSON record from A. An outcome record (what A keeps for jobs that stop) and
    anything that fails A's own contract are rejected with codes, never with document text."""
    data = json.loads(payload) if isinstance(payload, str | bytes) else payload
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
