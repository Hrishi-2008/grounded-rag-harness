"""B's input side (docs/component_b.md, "Integration with Component A").

A's `NormalizedDocument` is imported from component_a, never redefined (see a_schema.py).
The adapter turns it plus the manifest into `BInputDocument`; M1 turns that into
`EnrichedDocument`. Only A types B carries through unchanged (PageWarning, PageError,
Provenance) are reused here.
"""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from component_b.a_schema import PageError, PageWarning, Provenance

from .enums import TrustLevel


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IngestionManifest(Strict):
    """Business labels that A does not know. `access_control` can only narrow what A allows
    (intersection); it never widens it. Absent means "no narrowing"; an empty list means
    nobody, which quarantines the document."""

    document_id: str | None = None  # if given, must match A's
    tenant_id: str | None = None  # if given, must match A's
    source_path: str | None = None  # folder rules for doc_type
    filename: str | None = None
    doc_type: str | None = None
    owner_department: str | None = None
    access_control: list[str] | None = None
    trust_level: TrustLevel
    effective_date: date | None = None
    supersedes: str | None = None


class Locator(Strict):
    """Where something sits in the original. For PDF this is the page; for other formats it is
    A's Location (lines, paragraphs, rows or an HTML element)."""

    kind: Literal["page", "lines", "paragraphs", "rows", "html_element"]
    start: int | None = Field(default=None, ge=1)
    end: int | None = Field(default=None, ge=1)
    ref: str | None = None
    page_label: str | None = None


BlockType = Literal["heading", "paragraph", "list", "table"]


class InputBlock(Strict):
    block_id: str
    type: BlockType
    text: str
    heading_path: list[str]
    level: int | None = None
    table_id: str | None = None
    page_index: int = Field(ge=0, description="Position in BInputDocument.pages.")
    page_number: int | None = Field(default=None, ge=1)
    locator: Locator
    char_start: int = Field(ge=0, description="Offset of the block in its page's text.")
    char_end: int = Field(ge=0)
    skip_for_text: bool = Field(
        description="True for table blocks: tables are chunked from `tables`, not from text."
    )


class InputPage(Strict):
    page_index: int = Field(ge=0)
    page_number: int | None = Field(default=None, ge=1)
    page_label: str | None = None
    status: Literal["ok", "blank", "failed"]
    extraction_method: Literal["native", "ocr", "mixed", "none"]
    locator: Locator
    text: str
    blocks: list[InputBlock]


class InputSection(Strict):
    """Derived from a heading block."""

    title: str
    level: int = Field(ge=1)
    heading_path: list[str]
    page_index: int = Field(ge=0)
    page_number: int | None = Field(default=None, ge=1)
    locator: Locator
    char_start: int = Field(ge=0)
    block_id: str


class RowSource(Strict):
    """Where one row of a merged (continued) table came from in A's record."""

    table_id: str
    row_index: int = Field(ge=0, description="Index in that A table's rows.")
    page_number: int | None = Field(default=None, ge=1)
    locator: Locator


class InputTable(Strict):
    """From A's `tables`: A's `headers` is `header_row` here. `caption` is usually null."""

    table_id: str
    page_index: int | None = Field(default=None, ge=0)
    page_number: int | None = Field(default=None, ge=1)
    # Set only when A's per-page tables were joined as one table that continues on the next
    # page(s) (see adapters.component_a._merge_continued_tables): last page, the A table ids that
    # were joined, and the page of every row.
    page_end: int | None = Field(default=None, ge=1)
    table_ids: list[str] = Field(default_factory=list)
    row_pages: list[int] | None = None
    row_sources: list[RowSource] | None = None
    locator: Locator
    heading_path: list[str]
    caption: str | None = None
    header_row: list[str]
    rows: list[list[str]]


class BInputDocument(Strict):
    # From A
    trace_id: str
    ingestion_id: str
    tenant_id: str
    document_id: str
    document_version: str
    content_hash: str
    title: str | None = None
    language: str | None = None
    source_type: Literal["pdf", "docx", "txt", "csv", "html"]
    processing_status: Literal["completed", "partial"]
    security_status: Literal["passed"]
    redaction_status: Literal["applied", "not_required"]
    failed_pages: list[int] = Field(default_factory=list)
    provenance: Provenance
    warnings: list[PageWarning] = Field(default_factory=list)
    errors: list[PageError] = Field(default_factory=list)
    pages: list[InputPage]
    sections: list[InputSection]
    tables: list[InputTable]
    # From the manifest (and A's access_context)
    doc_type: str | None = None
    trust_level: TrustLevel
    effective_date: date | None = None
    owner_department: str | None = None
    supersedes: str | None = None
    access_control: list[str] = Field(min_length=1)


class Generation(Strict):
    """Identity of one indexed rendition of (tenant_id, document_id, document_version); see
    component_b/generation.py. `representation_id` is None until A sends a descriptor."""

    generation_id: str
    original_content_hash: str = Field(description="A's content_hash of the original bytes.")
    protected_digest: str = Field(description="sha256 of the protected page texts B indexes.")
    acl_digest: str
    policy_digest: str
    chunker_version: str
    embedding_version: str
    representation_id: str | None = None
    source_ingested_at: datetime = Field(description="A's provenance.ingested_at.")


class EnrichedDocument(BInputDocument):
    """Output of M1: `doc_type` and `title` are resolved, derived counts and flags added."""

    doc_type: str
    title: str
    page_count: int = Field(ge=0)
    section_count: int = Field(ge=0)
    flags: list[str] = Field(default_factory=list)
    generation: Generation
