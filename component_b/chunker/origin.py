"""Source maps (docs/component_b.md section 25). Pure and deterministic.

The chunker records where each chunk was taken from (a page interval, or a row range of a table)
and builds the segments from those positions, never by searching for text. Everything is then
checked against the source; any contradiction raises B_SOURCE_MAP_AMBIGUOUS, because a plausible
but wrong map is worse than no document.
"""

import hashlib
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, NoReturn

from component_b.contracts import (
    CellSegment,
    ChildChunk,
    ChunkOrigin,
    DocumentState,
    EnrichedDocument,
    ErrorCode,
    InputTable,
    RenderedSegment,
    RowSource,
    TextSegment,
)
from component_b.errors import raise_b

STAGE = "M2_chunk_origin"
log = logging.getLogger("component_b.chunker")


@dataclass(frozen=True)
class TextSource:
    page_index: int
    start: int
    end: int


@dataclass(frozen=True)
class TableSource:
    table: InputTable  # possibly merged from a table that continues over pages
    first_row: int
    n_rows: int


Source = TextSource | TableSource


@dataclass(frozen=True)
class Part:
    """One piece of a rendered table. `row` and `column` are set for cells only."""

    text: str
    role: Literal["cell", "header", "separator"]
    row: int = -1
    column: int = -1


def table_parts(header: Sequence[str], rows: Sequence[Sequence[str]]) -> list[Part]:
    """The rendered table as pieces: header line, then one line per row, cells joined by " | ".
    Cell values are A's, unchanged."""
    parts: list[Part] = []
    if header:
        parts.append(Part(" | ".join(header), "header"))
    for r, row in enumerate(rows):
        if parts:
            parts.append(Part("\n", "separator"))
        for c, value in enumerate(row):
            if c:
                parts.append(Part(" | ", "separator"))
            parts.append(Part(value, "cell", r, c))
    return parts


def render_table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    return "".join(p.text for p in table_parts(header, rows))


def exact_digest(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _refuse(doc: EnrichedDocument, chunk: ChildChunk, reason: str) -> NoReturn:
    """`reason` names ids and positions only, never document text."""
    message = f"no unambiguous source map for chunk {chunk.chunk_id}: {reason}"
    log.error(
        "B_SOURCE_MAP_AMBIGUOUS document_id=%s version=%s %s",
        doc.document_id,
        doc.document_version,
        message,
    )
    raise_b(
        ErrorCode.B_SOURCE_MAP_AMBIGUOUS,
        message,
        stage=STAGE,
        document_id=doc.document_id,
        document_version=doc.document_version,
        resulting_state=DocumentState.INDEX_FAILED,
    )


def _text_segments(doc: EnrichedDocument, chunk: ChildChunk, src: TextSource) -> list:
    page = doc.pages[src.page_index]
    if page.text[src.start : src.end] != chunk.text:
        _refuse(doc, chunk, f"text differs from page {src.page_index} [{src.start}:{src.end}]")
    ids = [b.block_id for p in doc.pages for b in p.blocks]
    segments: list = []
    pos = src.start

    def separator(upto: int) -> None:
        if page.text[pos:upto].strip():
            _refuse(doc, chunk, f"text at [{pos}:{upto}] belongs to no block")
        segments.append(
            RenderedSegment(
                chunk_start=pos - src.start, chunk_end=upto - src.start, role="separator"
            )
        )

    for blk in sorted(page.blocks, key=lambda b: b.char_start):
        if blk.skip_for_text or blk.char_start >= src.end or blk.char_end <= src.start:
            continue
        if ids.count(blk.block_id) != 1:
            _refuse(doc, chunk, f"block_id {blk.block_id} is not unique")
        if page.text[blk.char_start : blk.char_end] != blk.text:
            _refuse(doc, chunk, f"block {blk.block_id} is not at its offsets")
        start, end = max(blk.char_start, src.start), min(blk.char_end, src.end)
        if start < pos:
            _refuse(doc, chunk, f"block {blk.block_id} overlaps another block")
        if start > pos:
            separator(start)
        segments.append(
            TextSegment(
                chunk_start=start - src.start,
                chunk_end=end - src.start,
                block_id=blk.block_id,
                page_index=page.page_index,
                page_number=page.page_number,
                locator=blk.locator,
                block_start=start,
                block_end=end,
            )
        )
        pos = end
    if pos < src.end:
        separator(src.end)
    return segments


def _row_sources(table: InputTable) -> list[RowSource]:
    if table.row_sources:
        return table.row_sources
    return [
        RowSource(
            table_id=table.table_id,
            row_index=i,
            page_number=table.page_number,
            locator=table.locator,
        )
        for i in range(len(table.rows))
    ]


def _table_page(doc: EnrichedDocument, chunk: ChildChunk, row: RowSource) -> int:
    """page_index of an original table: the page that holds its table block. It must be one page,
    and agree with the page A gave the table."""
    claims = sum((t.table_ids or [t.table_id]).count(row.table_id) for t in doc.tables)
    if claims != 1:
        _refuse(doc, chunk, f"table_id {row.table_id} is not unique")
    pages = {
        (p.page_index, p.page_number)
        for p in doc.pages
        for b in p.blocks
        if b.table_id == row.table_id
    }
    if len(pages) != 1:
        _refuse(doc, chunk, f"table {row.table_id} has table blocks on {len(pages)} pages")
    ((page_index, page_number),) = pages
    if page_number != row.page_number:
        _refuse(
            doc,
            chunk,
            f"table {row.table_id} says page {row.page_number}, its block is on {page_number}",
        )
    return page_index


def _table_segments(doc: EnrichedDocument, chunk: ChildChunk, src: TableSource) -> list:
    table = src.table
    origins = _row_sources(table)
    if len(origins) != len(table.rows):
        _refuse(doc, chunk, f"table {table.table_id}: rows do not match their origins")
    rows = table.rows[src.first_row : src.first_row + src.n_rows]
    parts = table_parts(table.header_row, rows)
    if "".join(p.text for p in parts) != chunk.text:
        _refuse(doc, chunk, f"text differs from the rows of table {table.table_id}")
    pages: dict[str, int] = {}
    segments: list = []
    pos = 0
    for part in parts:
        start, pos = pos, pos + len(part.text)
        if pos == start:  # an empty cell has no text to cite
            continue
        if part.role != "cell":
            last = segments[-1] if segments else None
            if isinstance(last, RenderedSegment) and last.role == part.role:
                segments[-1] = last.model_copy(update={"chunk_end": pos})
            else:
                segments.append(RenderedSegment(chunk_start=start, chunk_end=pos, role=part.role))
            continue
        origin = origins[src.first_row + part.row]
        if table.header_row and part.column >= len(table.header_row):
            _refuse(doc, chunk, f"table {origin.table_id} has a cell without a column")
        if origin.table_id not in pages:
            pages[origin.table_id] = _table_page(doc, chunk, origin)
        segments.append(
            CellSegment(
                chunk_start=start,
                chunk_end=pos,
                table_id=origin.table_id,
                page_index=pages[origin.table_id],
                page_number=origin.page_number,
                locator=origin.locator,
                row_index=origin.row_index,
                column_index=part.column,
                column=table.header_row[part.column] if table.header_row else None,
            )
        )
    return segments


def build_origins(
    doc: EnrichedDocument, children: Sequence[ChildChunk], sources: Mapping[str, Source]
) -> list[ChunkOrigin]:
    """One ChunkOrigin per chunk, in chunk order. All or nothing."""
    out: list[ChunkOrigin] = []
    for chunk in children:
        src = sources.get(chunk.chunk_id)
        if src is None:
            _refuse(doc, chunk, "its source was not recorded")
        build = _text_segments if isinstance(src, TextSource) else _table_segments
        segments = build(doc, chunk, src)
        if not segments or segments[-1].chunk_end != len(chunk.text):
            _refuse(doc, chunk, "segments do not cover the chunk")
        out.append(
            ChunkOrigin(
                chunk_id=chunk.chunk_id,
                generation_id=doc.generation.generation_id,
                representation_id=doc.generation.representation_id,
                exact_digest=exact_digest(chunk.text),
                text_hash=chunk.text_hash,
                source_block_ids=chunk.metadata.source_block_ids,
                segments=segments,
                page_start=chunk.page_start,
                page_end=chunk.page_end,
                heading_path=chunk.section_path,
            )
        )
    return out
