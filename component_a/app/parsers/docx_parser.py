"""DOCX: heading styles, paragraphs, lists and tables, located by paragraph range.

Word has no reliable page numbers, so each top-level section (the highest heading level used, usually
Heading 1) becomes one entry in pages[]. Positions count the body's paragraphs and tables in order from
1, so a table takes one position. Headers, footers, footnotes and text boxes are not read in v1.0.
"""
import io
import re
import zipfile

import docx
from docx.table import Table as DocxTable
from docx.text.paragraph import Paragraph

from app.config import Settings
from app.parsers.base import EXTERNAL_LINK_MESSAGE, BlockIds, ParseResult, make_page
from app.processing.tables import HeadingPath, make_table, table_blocks
from app.schemas.errors import ErrorCode, IngestionError, WarningCode
from app.schemas.output import Block, Location, PageWarning

HEADING_STYLE = re.compile(r"^Heading (\d)$")
HYPERLINK = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink"


def _open(data: bytes, max_unzipped_bytes: int):
    """Checks the unpacked size before unpacking anything, then opens the document."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            if sum(info.file_size for info in package.infolist()) > max_unzipped_bytes:
                raise IngestionError(ErrorCode.RESOURCE_LIMIT_EXCEEDED)
        return docx.Document(io.BytesIO(data))
    except IngestionError:
        raise
    except Exception:                                   # missing parts, broken XML
        raise IngestionError(ErrorCode.CORRUPTED_FILE)


def _kind(paragraph: Paragraph) -> tuple[str, int | None]:
    style = paragraph.style.name if paragraph.style is not None else ""
    if m := HEADING_STYLE.match(style):
        return "heading", int(m.group(1))
    if style == "Title":
        return "heading", 1
    if style.startswith("List"):
        return "list", None
    return "paragraph", None


def _has_merged_cells(table: DocxTable) -> bool:
    """True when cells span columns or rows. python-docx repeats a merged value in every cell it spans."""
    return any(tc.grid_span > 1 or tc.vMerge is not None for tr in table._tbl.tr_lst for tc in tr.tc_lst)

def _margin_texts(document, part: str) -> list[str]:
    """Unique text lines from every header or footer (part is "header" or "footer")."""
    lines: list[str] = []
    for section in document.sections:
        parts = [getattr(section, part)]
        if section.different_first_page_header_footer:
            parts.append(getattr(section, f"first_page_{part}"))
        if document.settings.odd_and_even_pages_header_footer:
            parts.append(getattr(section, f"even_page_{part}"))
        for margin in parts:
            if margin.is_linked_to_previous:
                continue
            for element in margin.iter_inner_content():
                if isinstance(element, DocxTable):
                    raw = " | ".join(cell.text for row in element.rows for cell in row.cells)
                else:
                    raw = element.text
                text = " ".join(raw.split())
                if text and text not in lines:
                    lines.append(text)
    return lines
    
def parse_docx(data: bytes, settings: Settings) -> ParseResult:
    document = _open(data, settings.max_unzipped_size_mb * 1024 * 1024)

    items = []                       # (kind, level, payload, first position, last position)
    merged_positions = set()         # positions of tables with merged cells
    for position, element in enumerate(document.iter_inner_content(), start=1):
        if isinstance(element, DocxTable):
            raw = [[cell.text for cell in row.cells] for row in element.rows]
            items.append(("table", None, raw, position, position))
            if _has_merged_cells(element):
                merged_positions.add(position)
            continue
        text = " ".join(element.text.split())
        if not text:
            continue
        kind, level = _kind(element)
        if kind == "list" and items and items[-1][0] == "list" and items[-1][4] == position - 1:
            _, _, previous, first, _ = items.pop()             # join consecutive list items
            items.append(("list", None, f"{previous}\n- {text}", first, position))
            continue
        items.append((kind, level, f"- {text}" if kind == "list" else text, position, position))

    levels = [level for kind, level, *_ in items if kind == "heading"]
    top = min(levels) if levels else None
    sections: list[list] = []
    for item in items:
        if not sections or (item[0] == "heading" and item[1] == top):
            sections.append([])
        sections[-1].append(item)

    path, pages, tables, merged = HeadingPath(), [], [], []
    for number, section in enumerate(sections, start=1):
        next_id, blocks = BlockIds(f"s{number}"), []
        for kind, level, payload, first, last in section:
            location = Location(kind="paragraphs", start=first, end=last)
            if kind == "table":
                table = make_table(f"t{len(tables) + 1}", payload, None, location, path.current())
                if table:
                    tables.append(table)
                    if first in merged_positions:
                        merged.append(table.table_id)
                    blocks += table_blocks(table, next_id, settings.table_rows_per_block,
                                           lambda a, b, loc=location: loc)
                continue
            heading_path = path.enter(level, payload) if kind == "heading" else path.current()
            blocks.append(Block(block_id=next_id(), type=kind, text=payload, level=level,
                                heading_path=heading_path, location=location))
        pages.append(make_page(blocks, Location(kind="paragraphs", start=section[0][3], end=section[-1][4])))
    # Headers and footers have no paragraph number, so they follow the body as one extra section
    position = max((item[4] for item in items), default=0)
    next_id, blocks, start = BlockIds(f"s{len(pages) + 1}"), [], position + 1
    for part in ("header", "footer"):
        for text in _margin_texts(document, part):
            position += 1
            blocks.append(Block(block_id=next_id(), type="paragraph", text=text, level=None,
                                heading_path=[part.title()],
                                location=Location(kind="paragraphs", start=position, end=position)))
    if blocks:
        pages.append(make_page(blocks, Location(kind="paragraphs", start=start, end=position)))
    if not pages:
        pages = [make_page([], Location(kind="paragraphs", start=1, end=1))]
    external = any(rel.reltype == HYPERLINK and rel.is_external for rel in document.part.rels.values())
    warnings = [PageWarning(code=WarningCode.EXTERNAL_LINK, page_number=None, message=EXTERNAL_LINK_MESSAGE)] \
        if external else []
    title = (document.core_properties.title or "").strip() or \
        next((payload for kind, _, payload, *_ in items if kind == "heading"), None)
    return ParseResult(pages=pages, tables=tables, title=title, warnings=warnings, merged_tables=merged,
                       extractors={"docx": f"python-docx-{docx.__version__}"})
