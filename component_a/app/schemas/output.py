"""NormalizedDocument, contract v1.0: the only thing Component A sends to Component B."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.errors import (
    HASH_PATTERN, PAGE_ERROR_CODES, SCHEMA_VERSION, VERSION_PATTERN, ErrorCode, WarningCode,
)

SourceType = Literal["pdf", "docx", "txt", "csv", "html"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")   # A never emits fields outside the contract


class Location(Strict):
    """Where content sits in the original: a PDF page, or lines, paragraphs, rows or an HTML element."""
    kind: Literal["page", "lines", "paragraphs", "rows", "html_element"]
    start: int | None = Field(default=None, ge=1)
    end: int | None = Field(default=None, ge=1)
    ref: str | None = None

    @model_validator(mode="after")
    def has_a_position(self):
        if self.kind == "html_element":
            if not self.ref:
                raise ValueError("an html_element location needs ref")
        elif self.start is None or self.end is None or self.end < self.start:
            raise ValueError(f"a {self.kind} location needs start <= end")
        return self


class Block(Strict):
    block_id: str = Field(min_length=1)
    type: Literal["heading", "paragraph", "list", "table"]
    text: str
    heading_path: list[str]
    level: int | None = Field(default=None, ge=1)
    table_id: str | None = None
    location: Location | None = None

    @model_validator(mode="after")
    def type_specific_fields(self):
        if (self.type == "heading") != (self.level is not None):
            raise ValueError("level is set on heading blocks and only on them")
        if (self.type == "table") != (self.table_id is not None):
            raise ValueError("table_id is set on table blocks and only on them")
        return self


class Page(Strict):
    """One PDF page, or one logical segment of a TXT, CSV, HTML or DOCX file."""
    page_number: int | None = Field(ge=1)
    page_label: str | None = None
    location: Location
    status: Literal["ok", "blank", "failed"]
    extraction_method: Literal["native", "ocr", "mixed", "none"]
    text: str
    blocks: list[Block]

    @model_validator(mode="after")
    def text_matches_blocks(self):
        if self.text != "\n\n".join(b.text for b in self.blocks):
            raise ValueError("page text must equal its blocks joined by blank lines")
        if self.status in ("failed", "blank") and self.blocks:
            raise ValueError(f"a {self.status} page has no blocks and empty text")
        return self


class Table(Strict):
    table_id: str = Field(min_length=1)
    page_number: int | None = Field(ge=1)
    location: Location
    heading_path: list[str]
    caption: str | None = None
    headers: list[str] = Field(min_length=1)
    rows: list[list[str]]

    @model_validator(mode="after")
    def rows_match_headers(self):
        if any(len(row) != len(self.headers) for row in self.rows):
            raise ValueError("every row needs one cell per header")
        return self


class Provenance(Strict):
    source_id: str = Field(min_length=1)
    source_ref: str = Field(min_length=1)
    ingested_at: datetime
    pipeline_version: str = Field(min_length=1)
    extractors: dict[str, str]
    security_policy_version: str = Field(min_length=1)
    redaction_policy_version: str = Field(min_length=1)

    @model_validator(mode="after")
    def timestamp_has_timezone(self):
        if self.ingested_at.tzinfo is None:
            raise ValueError("ingested_at must include a timezone (UTC)")
        return self


class PageWarning(Strict):
    code: WarningCode
    page_number: int | None = Field(ge=1)
    message: str = Field(min_length=1)       # safe text: never document content or masked values


class PageError(Strict):
    code: ErrorCode
    page_number: int | None = Field(ge=1)
    message: str = Field(min_length=1)

    @model_validator(mode="after")
    def page_level_code(self):
        if self.code not in PAGE_ERROR_CODES:
            raise ValueError(f"{self.code.value} is not a page-level error")
        return self


class NormalizedDocument(Strict):
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    ingestion_id: str = Field(min_length=1)
    trace_id: str = Field(min_length=1)

    document_id: str = Field(min_length=1)
    document_version: str = Field(pattern=VERSION_PATTERN)
    version_action: Literal["new", "revision"]
    previous_version: str | None = Field(default=None, pattern=VERSION_PATTERN)
    content_hash: str = Field(pattern=HASH_PATTERN)     # SHA-256 of the original bytes, before redaction

    tenant_id: str = Field(min_length=1)
    source_type: SourceType
    mime_type: str = Field(min_length=1)                # detected, not declared
    title: str | None = None
    language: str | None = None
    page_count: int = Field(ge=1)

    provenance: Provenance
    access_context: dict                                 # verified by signature, copied unchanged

    pages: list[Page] = Field(min_length=1)
    tables: list[Table] = Field(default_factory=list)

    processing_status: Literal["completed", "partial"]
    security_status: Literal["passed", "failed", "unavailable"]
    redaction_status: Literal["applied", "not_required", "failed"]
    redaction_summary: dict[str, int] = Field(default_factory=dict)   # counts only, never values
    failed_pages: list[int] = Field(default_factory=list)
    warnings: list[PageWarning] = Field(default_factory=list)
    errors: list[PageError] = Field(default_factory=list)

    @model_validator(mode="after")
    def guarantees(self):
        _check_versions(self)
        _check_pages(self)
        _check_ids(self)
        _check_status(self)
        return self


def _check_versions(d: NormalizedDocument) -> None:
    number = int(d.document_version[1:])
    if d.version_action == "new":
        if d.previous_version is not None or number != 1:
            raise ValueError("a new document is v1 with no previous_version")
    elif d.previous_version is None or int(d.previous_version[1:]) >= number:
        raise ValueError("a revision needs a lower previous_version")


def _check_pages(d: NormalizedDocument) -> None:
    if d.page_count != len(d.pages):
        raise ValueError("page_count must equal the number of entries in pages")
    paginated = d.source_type == "pdf"
    for i, page in enumerate(d.pages, start=1):
        if paginated:
            if page.page_number != i or page.location.kind != "page" or page.location.start != i:
                raise ValueError("PDF pages are listed in order with real page numbers and page locations")
        elif page.page_number is not None or page.location.kind == "page":
            raise ValueError("TXT, CSV, HTML and DOCX use page_number null and a real location")
    for table in d.tables:
        if (table.page_number is None) == paginated:
            raise ValueError("table page_number follows the same rule as pages")
    failed = sorted(p.page_number for p in d.pages if p.status == "failed" and p.page_number)
    if d.failed_pages != failed:
        raise ValueError("failed_pages must list exactly the failed pages")


def _check_ids(d: NormalizedDocument) -> None:
    block_ids = [b.block_id for p in d.pages for b in p.blocks]
    table_ids = [t.table_id for t in d.tables]
    if len(block_ids) != len(set(block_ids)) or len(table_ids) != len(set(table_ids)):
        raise ValueError("block_id and table_id must be unique within a document version")
    missing = {b.table_id for p in d.pages for b in p.blocks if b.table_id} - set(table_ids)
    if missing:
        raise ValueError(f"table blocks point to unknown tables: {sorted(missing)}")


def _check_status(d: NormalizedDocument) -> None:
    image_gap = any(w.code is WarningCode.IMAGE_TEXT_MAY_BE_MISSING for w in d.warnings)
    incomplete = bool(d.failed_pages or d.errors or image_gap)
    if d.processing_status == "completed" and incomplete:
        raise ValueError("a record with failed pages, errors or missing image text cannot be completed")
    if d.processing_status == "partial" and not incomplete:
        raise ValueError("a partial record must say what is missing")
    if all(p.status == "failed" for p in d.pages):
        raise ValueError("a record with no usable page is an outcome record, not a NormalizedDocument")
    summary_used = any(n > 0 for n in d.redaction_summary.values())
    if d.redaction_status == "applied" and not summary_used:
        raise ValueError("applied redaction needs a redaction_summary with counts")
    if d.redaction_status == "not_required" and d.redaction_summary:
        raise ValueError("not_required redaction has an empty redaction_summary")


def releasable(doc: NormalizedDocument, allow_partial_delivery: bool) -> bool:
    """The final release check before a record is handed to B."""
    status_ok = doc.processing_status == "completed" or (
        allow_partial_delivery and doc.processing_status == "partial")
    return status_ok and doc.security_status == "passed" and doc.redaction_status in ("applied", "not_required")
