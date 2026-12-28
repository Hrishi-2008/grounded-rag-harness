"""What every parser returns. Stage 05 Extract fills this; stages 06 and 07 build the record from it."""
from dataclasses import dataclass, field

from app.schemas.output import Page, PageError, PageWarning, Table


@dataclass
class ParseResult:
    pages: list[Page]                         # in order; PDF pages carry real page numbers
    tables: list[Table] = field(default_factory=list)
    title: str | None = None                  # from the file's own metadata or first heading
    extractors: dict[str, str] = field(default_factory=dict)   # library and version, for provenance
    warnings: list[PageWarning] = field(default_factory=list)
    errors: list[PageError] = field(default_factory=list)      # page-level problems only
    needs_ocr: list[int] = field(default_factory=list)          # PDF pages with no usable text layer
    image_pages: list[int] = field(default_factory=list)        # PDF pages with text and an image
    merged_tables: list[str] = field(default_factory=list)      # tables with merged cells left unsplit

    @property
    def has_content(self) -> bool:
        return any(p.status == "ok" for p in self.pages)


class BlockIds:
    """Hands out block IDs in order within one page or section: p12-b1, p12-b2 or s3-b1, s3-b2."""

    def __init__(self, prefix: str):
        self.prefix, self.count = prefix, 0

    def __call__(self) -> str:
        self.count += 1
        return f"{self.prefix}-b{self.count}"


def make_page(blocks, location, page_number=None, method="native", page_label=None) -> Page:
    """A page whose text is its blocks joined by blank lines; blank when there are no blocks.

    page_label is the label printed in the file (a PDF's own page labels, such as "iv"), never a copy
    of the physical page number; None when the file defines none.
    """
    status = "ok" if blocks else "blank"
    return Page(page_number=page_number, page_label=page_label,
                location=location, status=status,
                extraction_method=method if blocks else "none",
                text="\n\n".join(b.text for b in blocks), blocks=blocks)


EXTERNAL_LINK_MESSAGE = "The document links to outside content, which was not fetched"
