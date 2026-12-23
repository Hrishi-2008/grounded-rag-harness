"""Scenarios 01 and 04 to 08 from the test plan, run through ingest() up to stage 05 Extract (with the
stage 03 risk checks).

Also checks that every parser's output already fits the NormalizedDocument contract, so Phase 4 only
has to normalize, protect and assemble.
"""
from datetime import datetime, timezone

import pytest

from app.pipeline import Job, document_status, ingest, stages_until
from app.schemas.errors import ErrorCode, OutcomeRecord
from app.schemas.output import NormalizedDocument
from tests.fixtures import synthetic as f


def run(tracker, data, filename, **overrides):
    """Stages 01 to 05; the full pipeline is tested in test_pipeline.py."""
    return ingest(data, f.request(filename=filename), f.settings(**overrides), tracker,
                  stages=stages_until("extract"))


def find(job: Job, text: str):
    return next((page, block) for page in job.parsed.pages for block in page.blocks if text in block.text)


# --- 01 Digital PDF ---------------------------------------------------------------------------
def test_01_digital_pdf(tracker):
    job = run(tracker, f.handbook_pdf(), "handbook.pdf")
    assert isinstance(job, Job)
    page, block = find(job, "Paid leave is 20 days per year.")
    assert page.page_number == 2 and page.extraction_method == "native"
    assert block.heading_path[-1] == "4.2 Leave Policy"


# --- 04 Table PDF -----------------------------------------------------------------------------
def test_04_table_pdf(tracker):
    job = run(tracker, f.handbook_pdf(), "handbook.pdf")
    table = job.parsed.tables[0]
    assert (table.page_number, table.headers, table.rows) == (2, f.LEAVE_HEADERS, f.LEAVE_ROWS)
    _, block = find(job, "Associate")
    assert block.table_id == table.table_id
    assert "Employee level: Associate | Annual leave: 20 days" in block.text   # value stays with its header


# --- 05 DOCX ----------------------------------------------------------------------------------
def test_05_docx(tracker):
    job = run(tracker, f.handbook_docx(), "handbook.docx")
    page, block = find(job, "Paid leave is 20 days per year.")
    assert block.heading_path == ["4 Employee Benefits", "4.2 Leave Policy"]
    assert page.location.kind == "paragraphs" and block.location.start == 4
    heading = next(b for b in page.blocks if b.text == "4.2 Leave Policy")
    assert heading.type == "heading" and heading.level == 2


# --- 06 Unicode TXT ---------------------------------------------------------------------------
def test_06_unicode_txt(tracker):
    job = run(tracker, f.UNICODE_TXT, "pay.txt")
    _, block = find(job, "Salary band")
    assert "\u20b950,000" in block.text and "\u221210\u00b0C" in block.text and "10\u201315 days" in block.text
    assert (block.location.kind, block.location.start, block.location.end) == ("lines", 3, 4)


# --- 07 Quoted CSV ----------------------------------------------------------------------------
def test_07_quoted_csv(tracker):
    job = run(tracker, f.QUOTED_CSV, "leave.csv")
    table = job.parsed.tables[0]
    assert [row[2] for row in table.rows] == ["Pro-rated, from joining", "Two lines: first, second", "\u2014"]
    assert all(len(row) == 3 for row in table.rows)


# --- 08 HTML with scripts ---------------------------------------------------------------------
def test_08_html_with_scripts(tracker):
    job = run(tracker, f.HANDBOOK_HTML, "handbook.html")
    text = " ".join(page.text for page in job.parsed.pages)
    assert "Paid leave is 20 days per year." in text and "Treat colleagues with respect." in text
    assert "SCRIPT-CANARY" not in text


# --- Done when: one sentence per format traces back to its page or line ------------------------
@pytest.mark.parametrize("data,filename,sentence,expected,overrides", [
    (f.handbook_pdf(), "h.pdf", "Paid leave is 20 days per year.", {"page_number": 2, "kind": "page", "start": 2}, {}),
    (f.handbook_docx(), "h.docx", "Paid leave is 20 days per year.", {"kind": "paragraphs", "start": 4}, {}),
    (f.UNICODE_TXT, "p.txt", "Water (H\u2082O)", {"kind": "lines", "start": 8}, {}),
    (f.QUOTED_CSV, "l.csv", "Manager", {"kind": "rows", "start": 4}, {"table_rows_per_block": 1}),
    (f.HANDBOOK_HTML, "h.html", "Paid leave is 20 days per year.",
     {"kind": "html_element", "ref": "/html[1]/body[1]/p[2]"}, {}),
])
def test_sentence_traces_back_to_its_place(tracker, data, filename, sentence, expected, overrides):
    page, block = find(run(tracker, data, filename, **overrides), sentence)
    where = block.location or page.location
    assert {k: getattr(page if k == "page_number" else where, k) for k in expected} == expected


# --- Scanned pages and files with nothing to read -------------------------------------------
def test_scanned_pdf_is_read_with_ocr(tracker):
    job = run(tracker, f.scanned_pdf(), "scan.pdf")
    page, block = find(job, f.SCANNED_SENTENCE)
    assert (page.page_number, page.extraction_method, block.block_id) == (1, "ocr", "p1-b1")


def test_blank_scan_is_empty(tracker):
    result = run(tracker, f.image_only_pdf(), "scan.pdf")
    assert isinstance(result, OutcomeRecord) and result.error_code is ErrorCode.EMPTY_FILE


def test_unreadable_scan_is_ocr_failed(tracker):
    result = run(tracker, f.unreadable_scan_pdf(), "scan.pdf")
    assert isinstance(result, OutcomeRecord)
    assert (result.error_code, result.failed_pages, result.retryable) == (ErrorCode.OCR_FAILED, [1], True)


def test_blank_pdf_is_empty(tracker):
    result = run(tracker, f.blank_pdf(), "blank.pdf")
    assert isinstance(result, OutcomeRecord) and result.error_code is ErrorCode.EMPTY_FILE


def test_broken_docx_xml_is_corrupted(tracker):
    result = run(tracker, f.docx_with_broken_xml(), "broken.docx")
    assert isinstance(result, OutcomeRecord) and result.error_code is ErrorCode.CORRUPTED_FILE


# --- Parser output already fits the contract --------------------------------------------------
@pytest.mark.parametrize("data,filename", [
    (f.handbook_pdf(), "h.pdf"), (f.handbook_docx(), "h.docx"), (f.UNICODE_TXT, "p.txt"),
    (f.QUOTED_CSV, "l.csv"), (f.HANDBOOK_HTML, "h.html"),
    (f.join_pdfs(f.text_pdf(["Page one text."]), f.scanned_pdf()), "text-and-scan.pdf"),
    (f.failed_page_pdf(), "failed-page.pdf"), (f.mixed_pdf(), "mixed.pdf"),
])
def test_parser_output_fits_the_contract(tracker, data, filename):
    job = run(tracker, data, filename)
    parsed = job.parsed
    record = NormalizedDocument(
        ingestion_id=job.ingestion_id, trace_id=job.trace_id, document_id=job.document_id,
        document_version=job.document_version, version_action=job.version_action,
        previous_version=job.previous_version, content_hash=job.content_hash, tenant_id="TENANT_ACME",
        source_type=job.validated.source_type, mime_type=job.validated.mime_type, title=parsed.title,
        page_count=len(parsed.pages),
        provenance={"source_id": "hr-portal", "source_ref": f.SOURCE_REF, "ingested_at": datetime.now(timezone.utc),
                    "pipeline_version": "component-a/1.0.0", "extractors": parsed.extractors,
                    "security_policy_version": "sec-v1", "redaction_policy_version": "redact-v1"},
        access_context=f.ACCESS, pages=parsed.pages, tables=parsed.tables,
        processing_status=document_status(parsed.pages, parsed.warnings), security_status="passed",
        redaction_status="not_required",
        failed_pages=sorted(p.page_number for p in parsed.pages if p.status == "failed" and p.page_number),
        warnings=parsed.warnings, errors=parsed.errors)
    assert record.page_count >= 1
