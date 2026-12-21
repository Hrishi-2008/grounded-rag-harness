"""Each parser on its own: structure, locations and the rules that keep content honest."""
import pytest

from app.parsers import PARSERS
from app.processing.tables import HeadingPath, make_table, row_text
from app.schemas.errors import ErrorCode, IngestionError, WarningCode
from app.schemas.output import Location
from tests.fixtures import synthetic as f


def blocks(result):
    return [b for p in result.pages for b in p.blocks]


def by_text(result, text):
    return next(b for b in blocks(result) if text in b.text)


# --- Shared helpers ---------------------------------------------------------------------------
def test_heading_path_climbs_and_descends():
    path = HeadingPath()
    assert path.enter(1, "4 Benefits") == ["4 Benefits"]
    assert path.enter(2, "4.2 Leave") == ["4 Benefits", "4.2 Leave"]
    assert path.enter(2, "4.3 Pay") == ["4 Benefits", "4.3 Pay"]
    assert path.enter(1, "5 Conduct") == ["5 Conduct"]


def test_table_cleanup_keeps_columns_aligned():
    table = make_table("t1", [["Level", ""], ["Intern", "10 days", "extra"], ["", ""]], None,
                      Location(kind="rows", start=2, end=3), [])
    assert table.headers == ["Level", "Column 2", "Column 3"]           # unnamed columns get a name
    assert table.rows == [["Intern", "10 days", "extra"]]               # empty rows dropped
    assert row_text(["Level", "Days"], ["Intern", ""]) == "Level: Intern"


# --- TXT --------------------------------------------------------------------------------------
def test_txt_structure_and_lines():
    r = PARSERS["txt"](f.UNICODE_TXT, f.settings())
    assert [(b.type, b.level) for b in blocks(r)] == [("heading", 1), ("paragraph", None), ("heading", 2),
                                                      ("paragraph", None), ("list", None)]
    para = by_text(r, "Salary band")
    assert (para.location.start, para.location.end) == (3, 4)            # two lines joined into one paragraph
    assert by_text(r, "H\u2082O").heading_path == ["Pay and leave", "Section 4.2"]
    assert r.title == "Pay and leave"


def test_txt_numbered_headings_split_sections():
    text = b"4 Benefits\n\nIntro.\n\n4.2 Leave Policy\n\nPaid leave is 20 days.\n\n5 Conduct\n\nBe kind.\n"
    r = PARSERS["txt"](text, f.settings())
    assert [p.location.model_dump(exclude_none=True) for p in r.pages] == [
        {"kind": "lines", "start": 1, "end": 7}, {"kind": "lines", "start": 9, "end": 11}]
    assert by_text(r, "Paid leave").heading_path == ["4 Benefits", "4.2 Leave Policy"]


def test_txt_without_headings_uses_line_windows():
    text = "\n\n".join(f"Sentence number {i}." for i in range(1, 11)).encode()   # 19 lines
    r = PARSERS["txt"](text, f.settings(txt_window_lines=8))
    assert len(r.pages) == 3 and all(p.page_number is None for p in r.pages)
    assert r.pages[0].location.start == 1 and r.pages[-1].location.end == 19


def test_txt_keeps_symbols_and_units():
    text = " ".join(b.text for b in blocks(PARSERS["txt"](f.UNICODE_TXT, f.settings())))
    for exact in ["\u20b950,000", "\u221210\u00b0C", "10\u201315 days", "H\u2082O", "cafe\u0301"]:
        assert exact in text                                             # NFC normalization is done later, in stage 06


# --- CSV --------------------------------------------------------------------------------------
def test_csv_quoted_commas_and_row_numbers():
    r = PARSERS["csv"](f.QUOTED_CSV, f.settings())
    table = r.tables[0]
    assert table.headers == ["Employee level", "Annual leave", "Note"]
    assert table.rows[0] == ["Intern", "10 days", "Pro-rated, from joining"]      # comma stayed in its cell
    assert table.rows[1] == ["Associate", "20 days", "Two lines: first, second"]  # one record over two lines
    assert (table.location.start, table.location.end) == (2, 4)
    assert r.pages[0].blocks[0].text.splitlines()[0] == \
        "Employee level: Intern | Annual leave: 10 days | Note: Pro-rated, from joining"


def test_csv_long_table_is_split_with_row_ranges():
    rows = "\n".join(f"Person {i},{i} days" for i in range(1, 6))
    r = PARSERS["csv"](f"Name,Leave\n{rows}\n".encode(), f.settings(table_rows_per_block=2))
    assert [(b.location.start, b.location.end) for b in r.pages[0].blocks] == [(2, 3), (4, 5), (6, 6)]
    assert {b.table_id for b in r.pages[0].blocks} == {"t1"}


def test_csv_header_only_is_blank():
    r = PARSERS["csv"](b"Name,Leave\n", f.settings())
    assert r.pages[0].status == "blank" and not r.tables and not r.has_content


# --- HTML -------------------------------------------------------------------------------------
def test_html_never_keeps_scripts_frames_or_handlers():
    r = PARSERS["html"](f.HANDBOOK_HTML, f.settings())
    everything = " ".join(b.text for b in blocks(r)) + " ".join(str(t.rows) for t in r.tables)
    assert "SCRIPT-CANARY" not in everything and "alert" not in everything and "steal" not in everything
    assert "Paid leave is 20 days per year." in everything


def test_html_sections_and_locations():
    r = PARSERS["html"](f.HANDBOOK_HTML, f.settings())
    assert [p.location.ref for p in r.pages] == ["/html[1]/body[1]", "#benefits", "/html[1]/body[1]/h1[2]"]
    assert by_text(r, "4.2 Leave Policy").location.ref == "#leave-policy"
    assert by_text(r, "Paid leave").heading_path == ["4 Employee Benefits", "4.2 Leave Policy"]
    assert by_text(r, "conduct guide").text == "See the conduct guide."
    assert r.title == "Employee Handbook"
    assert [w.code for w in r.warnings] == [WarningCode.EXTERNAL_LINK]


def test_html_comments_are_not_content():
    r = PARSERS["html"](b"<html><body><!-- HIDDEN --><p>Visible<br>text</p></body></html>", f.settings())
    assert [b.text for b in blocks(r)] == ["Visible text"]


# --- DOCX -------------------------------------------------------------------------------------
def test_docx_headings_lists_tables_and_positions():
    r = PARSERS["docx"](f.handbook_docx(), f.settings())
    assert [p.location.model_dump(exclude_none=True) for p in r.pages] == [
        {"kind": "paragraphs", "start": 1, "end": 1}, {"kind": "paragraphs", "start": 2, "end": 7},
        {"kind": "paragraphs", "start": 8, "end": 9}]
    assert by_text(r, "4.2 Leave Policy").level == 2
    assert by_text(r, "Paid leave").heading_path == ["4 Employee Benefits", "4.2 Leave Policy"]
    assert by_text(r, "HR portal").text == "- Apply through the HR portal\n- Give two weeks notice"
    assert r.tables[0].rows == f.LEAVE_ROWS and r.tables[0].location.start == 7
    assert r.warnings == []


def test_docx_external_link_warning():
    assert [w.code for w in PARSERS["docx"](f.handbook_docx(external_link=True), f.settings()).warnings] == \
        [WarningCode.EXTERNAL_LINK]


@pytest.mark.parametrize("data,overrides,code", [
    (f.docx_with_broken_xml(), {}, ErrorCode.CORRUPTED_FILE),
    (f.handbook_docx(), {"max_unzipped_size_mb": 0}, ErrorCode.RESOURCE_LIMIT_EXCEEDED),
])
def test_docx_refusals(data, overrides, code):
    with pytest.raises(IngestionError) as e:
        PARSERS["docx"](data, f.settings(**overrides))
    assert e.value.code is code


# --- PDF --------------------------------------------------------------------------------------
def test_pdf_headings_from_font_size():
    r = PARSERS["pdf"](f.handbook_pdf(), f.settings())
    headings = [(b.text, b.level) for b in blocks(r) if b.type == "heading"]
    assert headings == [("Employee Handbook", 1), ("4 Employee Benefits", 2), ("4.2 Leave Policy", 3)]
    assert by_text(r, "Paid leave").heading_path == ["Employee Handbook", "4 Employee Benefits", "4.2 Leave Policy"]
    assert r.title == "Employee Handbook 2026"                          # from the file's metadata


def test_pdf_page_numbers_and_block_ids():
    r = PARSERS["pdf"](f.handbook_pdf(), f.settings())
    assert [(p.page_number, p.location.start, p.status) for p in r.pages] == [(1, 1, "ok"), (2, 2, "ok")]
    assert [b.block_id for b in r.pages[1].blocks] == ["p2-b1", "p2-b2", "p2-b3"]


def test_pdf_page_without_text_layer_waits_for_ocr():
    r = PARSERS["pdf"](f.join_pdfs(f.text_pdf(["Page one text."]), f.image_only_pdf()), f.settings())
    assert [(p.page_number, p.status) for p in r.pages] == [(1, "ok"), (2, "failed")]
    assert r.needs_ocr == [2] and [(e.code, e.page_number) for e in r.errors] == [(ErrorCode.PARTIAL_EXTRACTION, 2)]


def test_pdf_blank_pages_and_links():
    blank = PARSERS["pdf"](f.blank_pdf(), f.settings())
    assert [p.status for p in blank.pages] == ["blank", "blank"] and not blank.has_content
    linked = PARSERS["pdf"](f.pdf_with_link(), f.settings())
    assert [(w.code, w.page_number) for w in linked.warnings] == [(WarningCode.EXTERNAL_LINK, 1)]
