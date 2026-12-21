"""The whole pipeline, stages 01 to 08: scenarios 16 and 17, quarantine, release and hold.

ingest() returns a NormalizedDocument (released to B), a HeldRecord (kept in A) or an OutcomeRecord
(stopped). Only a NormalizedDocument ever reaches B.
"""
import json
import logging

import pytest

from app import pipeline
from app.pipeline import HeldRecord, ingest
from app.schemas.errors import ErrorCode, OutcomeRecord
from app.schemas.output import NormalizedDocument, releasable
from app.security import malware_scanner
from tests.fixtures import synthetic as f


def run(tracker, data, filename, source_ref=f.SOURCE_REF, **overrides):
    return ingest(data, f.request(filename=filename, source_ref=source_ref), f.settings(**overrides), tracker)


def everything_stored(tracker) -> str:
    """Every value in every table of A's store, as one string."""
    rows = []
    for table in ("documents", "versions", "attempts", "records"):
        rows += [str(tuple(row)) for row in tracker.db.execute(f"SELECT * FROM {table}")]
    return "\n".join(rows)


# --- Clean files are released ------------------------------------------------------------------
@pytest.mark.parametrize("data,filename,source_type", [
    (f.handbook_pdf(), "h.pdf", "pdf"), (f.handbook_docx(), "h.docx", "docx"), (f.UNICODE_TXT, "p.txt", "txt"),
    (f.QUOTED_CSV, "l.csv", "csv"), (f.HANDBOOK_HTML, "h.html", "html"),
])
def test_clean_files_are_released(tracker, data, filename, source_type):
    record = run(tracker, data, filename)
    assert isinstance(record, NormalizedDocument) and releasable(record, allow_partial_delivery=False)
    assert (record.source_type, record.processing_status, record.security_status, record.redaction_status) == \
        (source_type, "completed", "passed", "not_required")
    assert (record.document_version, record.version_action, record.previous_version) == ("v1", "new", None)
    assert record.provenance.extractors and record.provenance.ingested_at.tzinfo is not None
    stored, released = tracker.record(record.ingestion_id)
    assert stored == record and released is True
    assert tracker.attempts()[-1]["status"] == "completed"


def test_text_is_normalized(tracker):
    record = run(tracker, f.UNICODE_TXT, "p.txt")
    assert "caf\u00e9 spelt" in record.pages[0].text and "cafe\u0301" not in record.pages[0].text   # NFC


def test_duplicates_and_revisions_need_no_manual_step(tracker):
    first = run(tracker, f.handbook_pdf(), "h.pdf")
    again = run(tracker, f.handbook_pdf(), "h.pdf")
    assert isinstance(again, OutcomeRecord) and again.error_code is ErrorCode.DUPLICATE_DOCUMENT
    assert again.existing.document_id == first.document_id
    changed = run(tracker, f.layout_pdf([[("h", "4.2 Leave Policy", 14), ("p", "Paid leave is 25 days per year.")]]), "h.pdf")
    assert (changed.document_id, changed.document_version, changed.version_action, changed.previous_version) == \
        (first.document_id, "v2", "revision", "v1")


# --- 16 Synthetic PII and secrets (canary values) ---------------------------------------------
def test_16_canaries_never_leave(tracker, caplog):
    with caplog.at_level(logging.INFO):
        record = run(tracker, f.canary_docx(), "contacts.docx")
    assert isinstance(record, NormalizedDocument), "a document with personal data is masked, not refused"
    output = record.model_dump_json()
    for value, where in f.CANARIES.items():
        assert value not in output, f"{value!r} from {where} reached the record"
        assert value not in caplog.text, f"{value!r} from {where} reached the logs"
        assert value not in everything_stored(tracker), f"{value!r} from {where} reached A's store"
    assert f.AADHAAR[:4] + " " + f.AADHAAR[4:8] not in output
    assert record.redaction_status == "applied"
    assert record.redaction_summary == {"PERSON": 4, "EMAIL": 1, "PHONE": 2, "GOV_ID": 2, "SECRET": 4}
    assert record.title == "Notes by [PERSON]"
    assert "Paid leave is 20 days per year." in output                         # facts survive


def test_16_masks_keep_locations(tracker):
    record = run(tracker, f.canary_docx(), "contacts.docx")
    blocks = [b for p in record.pages for b in p.blocks]
    assert [b.block_id for b in blocks] == [f"s1-b{i}" for i in range(1, 7)]
    assert blocks[1].text == "Contact [PERSON] at [EMAIL] or [PHONE]." and blocks[1].location.start == 2
    assert record.tables[0].rows == [["[PERSON]", "[PHONE]", "[SECRET]"]]


# --- 17 Scanner timeout -----------------------------------------------------------------------
def test_17_scanner_timeout_withholds_release(tracker, monkeypatch):
    monkeypatch.setattr(malware_scanner, "find_risks", lambda *a: __import__("time").sleep(2) or [])
    result = run(tracker, f.handbook_pdf(), "h.pdf", scanner_timeout_seconds=0.2)
    assert isinstance(result, OutcomeRecord)
    assert (result.error_code, result.processing_status, result.retryable) == (ErrorCode.SCAN_FAILED, "failed", True)
    assert tracker.record(result.ingestion_id) is None                          # nothing assembled, nothing sent
    assert tracker.latest_version(result.document_id).status == "failed"     # so a retry is processed again


# --- Risky files are quarantined -------------------------------------------------------------
@pytest.mark.parametrize("data,filename", [
    (f.pdf_with_javascript(), "policy.pdf"), (f.pdf_with_launch_action(), "policy.pdf"),
    (f.pdf_with_attachment(), "policy.pdf"), (f.docx_with_macro(), "policy.docx"),
    (f.docx_with_embedded_object(), "policy.docx"), (f.ANTIVIRUS_TEST_MARKER, "notes.txt"),
])
def test_risky_files_are_quarantined(tracker, data, filename):
    result = run(tracker, data, filename)
    assert isinstance(result, OutcomeRecord)
    assert (result.error_code, result.processing_status, result.retryable) == \
        (ErrorCode.SECURITY_BLOCKED, "quarantined", False)
    assert tracker.record(result.ingestion_id) is None


def test_zip_bomb_is_quarantined_before_unpacking(tracker):
    result = run(tracker, f.docx_zip_bomb(), "big.docx", max_unzipped_size_mb=1)
    assert result.error_code is ErrorCode.SECURITY_BLOCKED


# --- Limits and policies ----------------------------------------------------------------------
def test_page_too_large_to_render(tracker):
    result = run(tracker, f.oversized_page_pdf(), "poster.pdf")
    assert isinstance(result, OutcomeRecord) and result.error_code is ErrorCode.RESOURCE_LIMIT_EXCEEDED


def test_missing_rules_hold_the_job(tracker, tmp_path):
    result = run(tracker, f.handbook_pdf(), "h.pdf", yara_rules_dir=str(tmp_path))
    assert (result.error_code, result.retryable) == (ErrorCode.POLICY_UNAVAILABLE, True)


# --- Partial records are held ------------------------------------------------------------------
MIXED = f.join_pdfs(f.text_pdf(["Paid leave is 20 days per year."]), f.image_only_pdf())


def test_partial_record_is_held(tracker):
    result = run(tracker, MIXED, "mixed.pdf")
    assert isinstance(result, HeldRecord)
    assert (result.processing_status, result.failed_pages) == ("partial", [2])
    stored, released = tracker.record(result.ingestion_id)
    assert stored.processing_status == "partial" and released is False
    assert [(e.code, e.page_number) for e in stored.errors] == [(ErrorCode.PARTIAL_EXTRACTION, 2)]


def test_partial_record_is_released_when_allowed(tracker):
    result = run(tracker, MIXED, "mixed.pdf", allow_partial_delivery=True)
    assert isinstance(result, NormalizedDocument) and result.processing_status == "partial"
    assert result.failed_pages == [2]


# --- A record that breaks the contract never leaves ---------------------------------------------
def test_contract_violation_is_schema_invalid(tracker, monkeypatch):
    monkeypatch.setattr(pipeline, "document_status", lambda pages, warnings: "completed")   # a bug
    result = run(tracker, MIXED, "mixed.pdf")                                   # page 2 failed: not complete
    assert isinstance(result, OutcomeRecord) and result.error_code is ErrorCode.SCHEMA_INVALID
    assert tracker.record(result.ingestion_id) is None


# --- The records B receives ------------------------------------------------------------------
def test_exported_pipeline_records_are_valid():
    from scripts.export_pipeline_records import OUT_DIR
    files = sorted(OUT_DIR.glob("*.json"))
    assert len(files) == 6
    for file in files:
        record = NormalizedDocument.model_validate(json.loads(file.read_text()))
        assert releasable(record, allow_partial_delivery=False), file.name
