"""CSV: one table with headers; quoted commas stay in their column.

Rows are counted as records from 1, so the header is row 1 and data starts at row 2 (a quoted value may
span several physical lines and still be one row). The whole file is one entry in pages[] and one
table in tables[]; long tables are split into table blocks that each carry their own row range.
Blank records inside the data are kept as empty rows, so tables[0].rows[i] is always record
location.start + i of the original file.
"""
import csv
import io
import sys

from app.config import Settings
from app.parsers.base import BlockIds, ParseResult, make_page
from app.processing.tables import make_table, table_blocks
from app.schemas.output import Location


def parse_csv(data: bytes, settings: Settings) -> ParseResult:
    records = list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True))
    numbered = [(i, row) for i, row in enumerate(records, start=1) if any(c.strip() for c in row)]
    extractors = {"csv": f"python-{sys.version_info.major}.{sys.version_info.minor}"}
    if len(numbered) < 2:                                       # a header and no data rows
        return ParseResult(pages=[make_page([], Location(kind="rows", start=1, end=1))], extractors=extractors)

    header_row, first_data, last_data = numbered[0][0], numbered[1][0], numbered[-1][0]
    location = Location(kind="rows", start=first_data, end=last_data)
    table = make_table("t1", records[header_row - 1: last_data], None, location, [])

    def rows_location(first: int, last: int) -> Location:
        return Location(kind="rows", start=first_data + first, end=first_data + last)

    blocks = table_blocks(table, BlockIds("s1"), settings.table_rows_per_block, rows_location)
    return ParseResult(pages=[make_page(blocks, location)], tables=[table], extractors=extractors)
