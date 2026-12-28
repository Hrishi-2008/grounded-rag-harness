"""TXT: paragraphs and line ranges.

Blocks are runs of non-blank lines. A one-line block is a heading when it is a Markdown heading
("## Leave"), a numbered heading ("4.2 Leave Policy"), or the file's first line used as a title.
Each top-level section becomes one entry in pages[]; a file with no headings is split into windows
of txt_window_lines lines. Every block and entry is located by its line range, counted from 1.
"""
import re
import sys

from app.config import Settings
from app.parsers.base import BlockIds, ParseResult, make_page
from app.processing.tables import HeadingPath
from app.schemas.output import Block, Location

MARKDOWN_HEADING = re.compile(r"^(#{1,6})\s+(\S.*)$")
NUMBERED_HEADING = re.compile(r"^(\d+(?:\.\d+)*)\.?\s+[A-Z]\S*")
LIST_ITEM = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+\S")
SENTENCE_END = (".", ",", ";", ":", "!", "?")


def _runs(lines: list[str]) -> list[tuple[int, int]]:
    """(first, last) line numbers of each run of non-blank lines."""
    runs, start = [], None
    for number, line in enumerate(lines, start=1):
        if line.strip() and start is None:
            start = number
        elif not line.strip() and start is not None:
            runs.append((start, number - 1))
            start = None
    if start is not None:
        runs.append((start, len(lines)))
    return runs


def _heading(text: str, first_run: bool) -> tuple[int, str] | None:
    if len(text) > 120:
        return None
    if m := MARKDOWN_HEADING.match(text):
        return len(m.group(1)), m.group(2).strip()
    if m := NUMBERED_HEADING.match(text):
        if not text.endswith(SENTENCE_END):
            return m.group(1).count(".") + 1, text
    if first_run and not text.endswith(SENTENCE_END) and len(text) <= 80:
        return 1, text                                         # a title on the first line
    return None


def parse_txt(data: bytes, settings: Settings) -> ParseResult:
    lines = data.decode("utf-8-sig").splitlines()
    items = []                     # (kind, level, text, first_line, last_line)
    for index, (first, last) in enumerate(_runs(lines)):
        run = lines[first - 1:last]
        heading = _heading(run[0].strip(), index == 0) if len(run) == 1 else None
        if heading:
            items.append(("heading", heading[0], heading[1], first, last))
        elif all(LIST_ITEM.match(line) for line in run):
            items.append(("list", None, "\n".join(line.strip() for line in run), first, last))
        else:
            items.append(("paragraph", None, " ".join(line.strip() for line in run), first, last))

    levels = [level for kind, level, *_ in items if kind == "heading"]
    top = min(levels) if levels else None
    sections: list[list] = []
    for item in items:
        starts_section = top is not None and item[0] == "heading" and item[1] == top
        too_long = top is None and sections and item[4] - sections[-1][0][3] + 1 > settings.txt_window_lines
        if not sections or starts_section or too_long:
            sections.append([])
        sections[-1].append(item)

    path, pages = HeadingPath(), []
    for number, section in enumerate(sections, start=1):
        next_id, blocks = BlockIds(f"s{number}"), []
        for kind, level, text, first, last in section:
            heading_path = path.enter(level, text) if kind == "heading" else path.current()
            blocks.append(Block(block_id=next_id(), type=kind, text=text, level=level,
                                heading_path=heading_path, location=Location(kind="lines", start=first, end=last)))
        pages.append(make_page(blocks, Location(kind="lines", start=section[0][3], end=section[-1][4])))

    if not pages:                                              # validated earlier, but stay safe
        pages = [make_page([], Location(kind="lines", start=1, end=max(len(lines), 1)))]
    title = next((text for kind, _, text, *_ in items if kind == "heading"), None)
    return ParseResult(pages=pages, title=title,
                       extractors={"txt": f"python-{sys.version_info.major}.{sys.version_info.minor}"})
