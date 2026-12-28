"""Chunk contracts (docs/component_b.md sections 4 M2/M3 and 6.3)."""

from datetime import date
from typing import Self

from pydantic import Field, model_validator

from .document import Locator, Strict
from .enums import ChunkType, DocumentState, TrustLevel

SHA256_PATTERN = r"^sha256:[0-9a-f]{64}$"


class ParentChunk(Strict):
    parent_id: str
    document_id: str
    document_version: str
    text: str = Field(min_length=1)
    section_path: list[str]
    page_start: int | None = Field(default=None, ge=1)
    page_end: int | None = Field(default=None, ge=1)
    locator: Locator | None = None

    @model_validator(mode="after")
    def _pages_ordered(self) -> Self:
        if (self.page_start is None) != (self.page_end is None):
            raise ValueError("page_start and page_end are set together")
        if self.page_start is not None and self.page_end < self.page_start:
            raise ValueError("page_end must be >= page_start")
        return self


class ChunkMetadata(Strict):
    doc_type: str
    title: str
    trust_level: TrustLevel
    effective_date: date | None = None
    owner_department: str | None = None
    access_control: list[str] = Field(min_length=1)
    acl_version: int = Field(ge=1)
    trace_id: str = Field(min_length=1, description="A's trace_id, to join logs across A and B.")
    source_block_ids: list[str] = Field(
        min_length=1,
        description="A's block_id of every block the chunk text came from (a chunk can span "
        "several), so a citation can be traced with A's trace_passage script.",
    )


class ChildChunk(Strict):
    chunk_id: str
    parent_id: str
    document_id: str
    document_version: str
    tenant_id: str
    text: str = Field(min_length=1)
    context_header: str
    chunk_type: ChunkType
    section_path: list[str]
    page_start: int | None = Field(default=None, ge=1)
    page_end: int | None = Field(default=None, ge=1)
    locator: Locator | None = None
    char_start: int | None = Field(
        default=None,
        ge=0,
        description="Code point offset of the text in A's page text. Null for table chunks, whose "
        "text is rendered by B: use ChunkOrigin.",
    )
    char_end: int | None = Field(default=None, ge=0)
    ordinal: int = Field(ge=0)
    token_count: int = Field(ge=1)
    text_hash: str = Field(pattern=SHA256_PATTERN)
    split_reason: str | None = None
    duplicate_of: str | None = None
    metadata: ChunkMetadata
    chunker_version: str

    @model_validator(mode="after")
    def _ranges_ordered(self) -> Self:
        if (self.page_start is None) != (self.page_end is None):
            raise ValueError("page_start and page_end are set together")
        if self.page_start is not None and self.page_end < self.page_start:
            raise ValueError("page_end must be >= page_start")
        if self.page_start is None and self.locator is None:
            raise ValueError("every chunk needs a page or a locator")
        if (self.char_start is None) != (self.char_end is None):
            raise ValueError("char_start and char_end are set together")
        if (self.chunk_type == ChunkType.TABLE) != (self.char_start is None):
            raise ValueError("table chunks have no page offsets; other chunks have them")
        if self.char_start is not None and self.char_end < self.char_start:
            raise ValueError("char_end must be >= char_start")
        return self

    @property
    def embed_text(self) -> str:
        """Text that is embedded and BM25-indexed: header + raw text. Citations use `text`."""
        return f"{self.context_header}\n{self.text}"


class EmbeddedChunk(ChildChunk):
    vector: list[float]
    embedding_version: str


class ChunkRecord(ChildChunk):
    """What C and D receive. Never carries the vector."""

    generation_id: str = Field(
        min_length=1, description="The indexed rendition of this document version."
    )
    status: DocumentState
    is_latest: bool
    embedding_version: str
