"""ChunkOrigin: the companion record that maps every part of a chunk to its source
(docs/component_b.md section 25; blueprint contract 'ChunkOrigin', companion v1).

All offsets are Unicode code points (Python `str` indices), half-open [start, end). They are not
bytes and not UTF-16 units.
"""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from .chunks import SHA256_PATTERN
from .document import Locator, Strict

ORIGIN_SCHEMA_VERSION = "component-b.chunk-origin.v1"


class _Segment(Strict):
    chunk_start: int = Field(ge=0, description="Code point offset in the chunk text (inclusive).")
    chunk_end: int = Field(ge=1, description="Code point offset in the chunk text (exclusive).")

    @model_validator(mode="after")
    def _non_empty(self) -> Self:
        if self.chunk_end <= self.chunk_start:
            raise ValueError("a segment is a non-empty half-open interval")
        return self


class TextSegment(_Segment):
    """A's protected text, unchanged: page_text[block_start:block_end] ==
    chunk_text[chunk_start:chunk_end]."""

    kind: Literal["text"] = "text"
    block_id: str
    page_index: int = Field(ge=0, description="Position of the page in A's `pages`.")
    page_number: int | None = Field(default=None, ge=1)
    locator: Locator
    block_start: int = Field(
        ge=0, description="Code point offset in A's protected PAGE text (inside this block)."
    )
    block_end: int = Field(ge=1, description="Exclusive end offset in A's protected page text.")

    @model_validator(mode="after")
    def _same_length(self) -> Self:
        if self.block_end - self.block_start != self.chunk_end - self.chunk_start:
            raise ValueError("source and chunk intervals have the same length")
        return self


class CellSegment(_Segment):
    """One cell of one of A's ORIGINAL tables (never a merged continuation table). The chunk
    interval holds exactly A's cell value."""

    kind: Literal["cell"] = "cell"
    table_id: str
    page_index: int = Field(ge=0)
    page_number: int | None = Field(default=None, ge=1)
    locator: Locator
    row_index: int = Field(ge=0, description="0-based index in that original table's `rows`.")
    column_index: int = Field(ge=0, description="0-based; header names may repeat.")
    column: str | None = Field(default=None, description="A's header name of the column.")


class RenderedSegment(_Segment):
    """Text B generated (repeated header row, separators). NOT source: never cite it."""

    kind: Literal["rendered"] = "rendered"
    role: Literal["header", "separator"]


Segment = Annotated[TextSegment | CellSegment | RenderedSegment, Field(discriminator="kind")]


class ChunkOrigin(Strict):
    """Source map of one chunk. Segments are ordered and cover the whole chunk text with no gap
    or overlap."""

    schema_version: Literal["component-b.chunk-origin.v1"] = ORIGIN_SCHEMA_VERSION
    offset_unit: Literal["unicode_code_point"] = "unicode_code_point"
    chunk_id: str
    generation_id: str
    representation_id: str | None = Field(
        default=None, description="A's representation descriptor; null until A provides it."
    )
    exact_digest: str = Field(
        pattern=SHA256_PATTERN,
        description="sha256 of the UTF-8 chunk text exactly as stored (no normalization).",
    )
    text_hash: str = Field(
        pattern=SHA256_PATTERN,
        description="sha256 of the NORMALIZED (whitespace-collapsed) text. Not for integrity.",
    )
    source_block_ids: list[str] = Field(min_length=1, description="A's block ids, in order.")
    segments: list[Segment] = Field(min_length=1)
    page_start: int | None = Field(default=None, ge=1)
    page_end: int | None = Field(default=None, ge=1)
    heading_path: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _contiguous(self) -> Self:
        pos = 0
        for s in self.segments:
            if s.chunk_start != pos:
                raise ValueError("segments must cover the chunk without gaps or overlaps")
            pos = s.chunk_end
        return self
