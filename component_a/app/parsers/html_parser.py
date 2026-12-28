"""HTML: headings, paragraphs, lists and tables. Nothing in the page is ever run.

Beautiful Soup only reads the markup. Scripts, styles, frames, embedded objects and forms are removed
before any text is taken, and attributes (event handlers, links) never reach the output. Each
top-level section starts at a heading of the highest level used; sections and blocks are located by
the element's id ("#leave-policy") or, without one, by its path in the page ("/html/body/h2[2]").
"""
from urllib.parse import urlparse

import bs4
from bs4 import BeautifulSoup, NavigableString, Tag
from bs4.element import PreformattedString

from app.config import Settings
from app.parsers.base import EXTERNAL_LINK_MESSAGE, BlockIds, ParseResult, make_page
from app.processing.tables import HeadingPath, make_table, table_blocks
from app.schemas.errors import WarningCode
from app.schemas.output import Block, Location, PageWarning

REMOVED = ["script", "style", "noscript", "template", "iframe", "frame", "frameset", "object", "embed",
           "applet", "svg", "canvas", "form", "input", "button", "select", "textarea", "link", "meta"]
HEADINGS = ["h1", "h2", "h3", "h4", "h5", "h6"]
TARGETS = HEADINGS + ["p", "ul", "ol", "table", "pre", "blockquote", "dl"]
BREAKS = set(TARGETS) | {"br", "div", "li", "tr", "td", "th", "dt", "dd", "section", "article", "header",
                         "footer", "main", "nav", "aside", "figure", "figcaption", "address"}


def element_ref(el: Tag) -> str:
    """#id when the element has one, otherwise its XPath, for example /html/body/section[2]/h2[1]."""
    if el.get("id"):
        return f"#{el['id']}"
    parts = []
    while isinstance(el, Tag) and el.name != "[document]":
        index = sum(1 for s in el.find_previous_siblings(el.name)) + 1
        parts.append(f"{el.name}[{index}]")
        el = el.parent
    return "/" + "/".join(reversed(parts))


def _text(el: Tag) -> str:
    """Visible text with single spaces. Inline tags join without a gap ("guide." not "guide ."); block
    tags and <br> separate words. Comments and other markup declarations are never read."""
    parts = []
    for node in el.descendants:
        if isinstance(node, NavigableString):
            if not isinstance(node, PreformattedString):
                parts.append(str(node))
        elif node.name in BREAKS:
            parts.append(" ")
    return " ".join("".join(parts).split())


def _has_external_links(soup: BeautifulSoup) -> bool:
    for el in soup.find_all(["a", "img", "iframe", "script", "link", "source", "video", "audio"]):
        url = el.get("href") or el.get("src") or ""
        if urlparse(url).scheme in ("http", "https", "ftp") or url.startswith("//"):
            return True
    return False


def _blocks_in_order(body: Tag) -> list[Tag]:
    """Block elements in reading order, skipping ones inside another captured block (a p inside a li)."""
    found, seen = [], set()
    for el in body.find_all(TARGETS + ["div"]):
        if any(id(parent) in seen for parent in el.parents):
            continue
        if el.name == "div":
            if el.find(TARGETS) or not _text(el):
                continue                                 # a wrapper; its children are captured instead
        found.append(el)
        seen.add(id(el))
    if not found and _text(body):
        found = [body]                                   # plain text with no block elements at all
    return found


def parse_html(data: bytes, settings: Settings) -> ParseResult:
    soup = BeautifulSoup(data.decode("utf-8-sig"), "html.parser")
    external = _has_external_links(soup)
    title = _text(soup.title) if soup.title else None
    for el in soup.find_all(REMOVED):
        el.decompose()
    body = soup.body or soup

    elements = _blocks_in_order(body)
    levels = [int(el.name[1]) for el in elements if el.name in HEADINGS and _text(el)]
    top = min(levels) if levels else None

    sections: list[tuple[str, list[Tag]]] = []
    for el in elements:
        if not sections or (top and el.name == f"h{top}" and _text(el)):
            ref = element_ref(el) if el.name in HEADINGS else (element_ref(body) if body.name else "/")
            sections.append((ref, []))
        sections[-1][1].append(el)

    path, pages, tables, merged = HeadingPath(), [], [], []
    for number, (ref, section) in enumerate(sections, start=1):
        next_id, blocks = BlockIds(f"s{number}"), []
        for el in section:
            location = Location(kind="html_element", ref=element_ref(el))
            if el.name == "table":
                raw = [[_text(c) for c in tr.find_all(["th", "td"])] for tr in el.find_all("tr")]
                table = make_table(f"t{len(tables) + 1}", raw, None, location, path.current())
                if table:
                    tables.append(table)
                    if _has_spans(el):
                        merged.append(table.table_id)
                    blocks += table_blocks(table, next_id, settings.table_rows_per_block,
                                           lambda a, b, loc=location: loc)
                continue
            if el.name in ("ul", "ol"):
                items = [_text(li) for li in el.find_all("li", recursive=False)]
                text, kind = "\n".join(f"- {i}" for i in items if i), "list"
            elif el.name == "pre":
                text, kind = el.get_text().strip("\n"), "paragraph"
            else:
                text, kind = _text(el), "heading" if el.name in HEADINGS else "paragraph"
            if not text:
                continue
            level = int(el.name[1]) if kind == "heading" else None
            heading_path = path.enter(level, text) if kind == "heading" else path.current()
            blocks.append(Block(block_id=next_id(), type=kind, text=text, level=level,
                                heading_path=heading_path, location=location))
        pages.append(make_page(blocks, Location(kind="html_element", ref=ref)))

    if not pages:
        pages = [make_page([], Location(kind="html_element", ref="/html/body"))]
    warnings = [PageWarning(code=WarningCode.EXTERNAL_LINK, page_number=None, message=EXTERNAL_LINK_MESSAGE)] \
        if external else []
    return ParseResult(pages=pages, tables=tables, title=title or None, warnings=warnings, merged_tables=merged,
                       extractors={"html": f"beautifulsoup4-{bs4.__version__}"})


def _has_spans(table: Tag) -> bool:
    """True when a cell spans columns or rows. Spans are not expanded, so later cells may sit one column left."""
    for cell in table.find_all(["th", "td"]):
        for attribute in ("colspan", "rowspan"):
            value = str(cell.get(attribute, "1")).strip()
            if value not in ("", "1", "0"):
                return True
    return False
