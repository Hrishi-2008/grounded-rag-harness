"""Digital PDF with pdfplumber: text per page, headings from font size, ruled tables.

One entry in pages[] per physical page, with the real page number. page_label is the PDF's own label
for the page (for example "iv" in a front section) and is null when the PDF defines no labels; it is
never a copy of the page number. A line noticeably larger than the
body text (pdf_heading_ratio) is a heading; heading levels follow the sizes used, largest first. Tables
are found from their ruling lines and kept with headers and rows.

A page with no usable text layer (a scan, text that cannot be decoded, or a page that could not be read)
is marked failed and listed in needs_ocr; a page with text and an image is listed in image_pages. Stage
05 then runs OCR on both lists (app/parsers/ocr.py). On its own, this parser never drops a page.
"""
import io
import re
from collections import Counter
from statistics import median
from urllib.parse import urlparse

import pdfplumber
from pdfminer.pdfdocument import PDFNoPageLabels

from app.config import Settings
from app.parsers.base import EXTERNAL_LINK_MESSAGE, BlockIds, ParseResult
from app.processing.tables import HeadingPath, make_table, table_blocks
from app.schemas.errors import ErrorCode, IngestionError, WarningCode
from app.schemas.output import Block, Location, Page, PageError, PageWarning

LIST_START = re.compile(r"^(?:[•▪◦‣\-–*]|\d+[.)])\s+\S")
NO_TEXT_LAYER = "The page has no readable text layer"
UNREADABLE_PAGE = "The page could not be read"


def _inside(line: dict, box: tuple) -> bool:
    x = (line["x0"] + line["x1"]) / 2
    y = (line["top"] + line["bottom"]) / 2
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def _size(line: dict) -> float:
    sizes = [c["size"] for c in line["chars"] if c["text"].strip()]
    return round(median(sizes), 1) if sizes else 0.0


def _unreadable(text: str) -> bool:
    """pdfplumber writes (cid:123) for glyphs it cannot map to letters."""
    tokens = text.split()
    return bool(tokens) and sum("(cid:" in t for t in tokens) / len(tokens) > 0.3


def _read_page(page) -> dict:
    tables = page.find_tables()
    boxes = [t.bbox for t in tables]
    lines = [dict(line, size=_size(line)) for line in page.extract_text_lines(return_chars=True, strip=True)
             if line["text"].strip() and not any(_inside(line, b) for b in boxes)]
    unreadable = bool(lines) and _unreadable(" ".join(line["text"] for line in lines))
    if unreadable:
        lines = []
    links = [link.get("uri") or "" for link in page.hyperlinks]
    return {"lines": lines, "tables": [(t.bbox[1], t.extract()) for t in tables],
            "images": bool(page.images), "unreadable": unreadable,
            "external": any(urlparse(u).scheme in ("http", "https", "ftp") for u in links)}


def _group(lines: list[dict], levels: dict[float, int]) -> list[dict]:
    """Lines into headings, list items and paragraphs, in reading order."""
    groups = []
    for line in lines:
        level = levels.get(line["size"])
        kind = "heading" if level else ("list" if LIST_START.match(line["text"]) else "paragraph")
        prev = groups[-1] if groups else None
        close = prev is not None and line["top"] - prev["bottom"] <= 0.75 * max(line["size"], 1)
        if prev and close and kind == prev["kind"] and (kind != "heading" or prev["level"] == level):
            joiner = "\n" if kind == "list" else " "
            prev["text"] += joiner + line["text"]
            prev["bottom"] = line["bottom"]
        elif prev and close and kind == "paragraph" and prev["kind"] == "list" and not LIST_START.match(line["text"]):
            prev["text"] += " " + line["text"]                 # a list item that wraps onto a new line
            prev["bottom"] = line["bottom"]
        else:
            groups.append({"kind": kind, "level": level, "text": line["text"], "top": line["top"],
                           "bottom": line["bottom"]})
    return groups


def _page_labels(pdf, count: int) -> dict[int, str]:
    """The labels the PDF itself defines, by physical page number. Empty when it defines none."""
    try:
        labels = pdf.doc.get_page_labels()
        return {n: str(label) for n, label in zip(range(1, count + 1), labels)}
    except PDFNoPageLabels:
        return {}
    except Exception:                                   # a broken label tree is not worth failing the file
        return {}


def parse_pdf(data: bytes, settings: Settings) -> ParseResult:
    try:
        pdf = pdfplumber.open(io.BytesIO(data), password="")
    except Exception:
        raise IngestionError(ErrorCode.CORRUPTED_FILE)
    with pdf:
        read = []
        for page in pdf.pages:
            try:
                read.append(_read_page(page))
            except Exception:
                read.append(None)                              # this page failed; the others go on
        raw_title = (pdf.metadata or {}).get("Title")
        labels = _page_labels(pdf, len(read))

    sizes = Counter(line["size"] for r in read if r for line in r["lines"] for _ in line["chars"])
    body = sizes.most_common(1)[0][0] if sizes else 0.0
    heading_sizes = sorted({s for s in sizes if body and s >= body * settings.pdf_heading_ratio}, reverse=True)
    levels = {s: min(i, 6) for i, s in enumerate(heading_sizes, start=1)}

    path, pages, tables, errors, warnings = HeadingPath(), [], [], [], []
    needs_ocr, image_pages, merged = [], [], []
    for number, r in enumerate(read, start=1):
        location = Location(kind="page", start=number, end=number)
        if r is None:
            needs_ocr.append(number)                           # OCR may still read what the parser could not
            pages.append(Page(page_number=number, page_label=labels.get(number), location=location, status="failed",
                              extraction_method="none", text="", blocks=[]))
            errors.append(PageError(code=ErrorCode.PARTIAL_EXTRACTION, page_number=number, message=UNREADABLE_PAGE))
            continue
        next_id, blocks = BlockIds(f"p{number}"), []
        items = [(g["top"], "text", g) for g in _group(r["lines"], levels)] + \
                [(top, "table", rows) for top, rows in r["tables"]]
        for _, kind, item in sorted(items, key=lambda i: i[0]):
            if kind == "table":
                table = make_table(f"t{len(tables) + 1}", item, number, location, path.current())
                if table:
                    tables.append(table)
                    if any(cell is None for row in item for cell in row):
                        merged.append(table.table_id)          # a spanned cell; its value is left blank
                    blocks += table_blocks(table, next_id, settings.table_rows_per_block)
                continue
            heading_path = path.enter(item["level"], item["text"]) if item["kind"] == "heading" else path.current()
            blocks.append(Block(block_id=next_id(), type=item["kind"], text=item["text"], level=item["level"],
                                heading_path=heading_path))
        if r["external"]:
            warnings.append(PageWarning(code=WarningCode.EXTERNAL_LINK, page_number=number,
                                        message=EXTERNAL_LINK_MESSAGE))
        if blocks:
            if r["images"]:
                image_pages.append(number)                     # OCR checks these for text inside images
            pages.append(Page(page_number=number, page_label=labels.get(number), location=location, status="ok",
                              extraction_method="native", text="\n\n".join(b.text for b in blocks), blocks=blocks))
        elif r["images"] or r["unreadable"]:
            needs_ocr.append(number)                           # OCR reads these
            pages.append(Page(page_number=number, page_label=labels.get(number), location=location, status="failed",
                              extraction_method="none", text="", blocks=[]))
            errors.append(PageError(code=ErrorCode.PARTIAL_EXTRACTION, page_number=number, message=NO_TEXT_LAYER))
        else:
            pages.append(Page(page_number=number, page_label=labels.get(number), location=location, status="blank",
                              extraction_method="none", text="", blocks=[]))

    title = raw_title.strip() if isinstance(raw_title, str) and raw_title.strip() else None
    if title is None:
        title = next((b.text for p in pages for b in p.blocks if b.type == "heading"), None)
    return ParseResult(pages=pages, tables=tables, title=title, warnings=warnings, errors=errors,
                       needs_ocr=needs_ocr, image_pages=image_pages, merged_tables=merged,
                       extractors={"pdf": f"pdfplumber-{pdfplumber.__version__}"})
