"""Layout helpers shared by every parser: heading paths, block IDs and tables.

A table is kept twice on purpose: structured in tables[] (headers + rows), and as table blocks whose
text keeps each value next to its header ("Header: value | Header: value"), so a chunk of text never
loses which number belongs to which row.
"""
from app.schemas.output import Block, Location, Table


class HeadingPath:
    """Tracks the headings above the current position, from the top level down."""

    def __init__(self):
        self._stack: list[tuple[int, str]] = []

    def enter(self, level: int, text: str) -> list[str]:
        """Call on a heading; returns the heading's own path, which ends with itself."""
        while self._stack and self._stack[-1][0] >= level:
            self._stack.pop()
        self._stack.append((level, text))
        return self.current()

    def current(self) -> list[str]:
        return [text for _, text in self._stack]


def clean_cell(value) -> str:
    return " ".join(str(value or "").split())          # line breaks inside a cell become spaces


def make_table(table_id: str, raw_rows: list[list], page_number: int | None, location: Location,
               heading_path: list[str]) -> Table | None:
    """The first row with any text is the header. Rows are padded or cut to the widest row.

    Blank rows before the first data row and after the last one are dropped; blank rows in between are
    kept as empty cells, so rows[i] is always data row i + 1 of the original table. None if no text.
    """
    rows = [[clean_cell(c) for c in row] for row in raw_rows]
    filled = [i for i, row in enumerate(rows) if any(row)]
    if not filled:
        return None
    header, body = rows[filled[0]], rows[filled[0] + 1: filled[-1] + 1]
    while body and not any(body[0]):
        body = body[1:]
    width = max(len(r) for r in rows)
    headers = [h or f"Column {i}" for i, h in enumerate(header + [""] * (width - len(header)), start=1)]
    body = [(r + [""] * width)[:width] for r in body]
    return Table(table_id=table_id, page_number=page_number, location=location,
                 heading_path=list(heading_path), headers=headers, rows=body)


def row_text(headers: list[str], row: list[str]) -> str:
    return " | ".join(f"{h}: {v}" for h, v in zip(headers, row) if v)


def table_blocks(table: Table, next_block_id, rows_per_block: int,
                 location_for_rows=None) -> list[Block]:
    """Table text in blocks of at most rows_per_block rows, each pointing at the same table.

    location_for_rows(first_index, last_index) may give each block a finer location (CSV row ranges);
    indexes count data rows from 0. A table with a header but no rows still gets one block: the header.
    """
    if not table.rows:
        return [Block(block_id=next_block_id(), type="table", table_id=table.table_id,
                      text=" | ".join(table.headers), heading_path=table.heading_path)]
    blocks = []
    for start in range(0, len(table.rows), rows_per_block):
        chunk = table.rows[start:start + rows_per_block]
        text = "\n".join(t for t in (row_text(table.headers, r) for r in chunk) if t)
        if not text:
            continue
        location = location_for_rows(start, start + len(chunk) - 1) if location_for_rows else None
        blocks.append(Block(block_id=next_block_id(), type="table", table_id=table.table_id, text=text,
                            heading_path=table.heading_path, location=location))
    return blocks
