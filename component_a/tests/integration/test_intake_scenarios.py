"""Scenarios 09 to 15, 19 and 20 from the test plan: intake (stages 01 and 02) through ingest().

Accepted jobs come back as a Job here because only the intake stages run; test_pipeline.py runs all eight. A job that stops comes back as an
OutcomeRecord, is stored in the tracker, and never reaches Component B.
"""
import io
import json
import logging

import pytest

from app.pipeline import STAGES, Job, ingest, stages_until
from app.schemas.errors import ErrorCode, OutcomeRecord
from tests.fixtures import synthetic as f


def run(tracker, data, req=None, **settings_overrides):
    """Intake only (stages 01 and 02); the full pipeline is tested in test_pipeline.py."""
    return ingest(data, req or f.request(), f.settings(**settings_overrides), tracker,
                  stages=stages_until("identify"))


def finish_ok(tracker, job: Job):
    """Stands in for stages 03 to 08, which arrive in later phases."""
    tracker.finish(job.ingestion_id, "completed")


def assert_stopped(result, code: ErrorCode, status: str, retryable: bool = False):
    assert isinstance(result, OutcomeRecord), "the job should have stopped"
    assert result.error_code is code and result.processing_status == status
    assert result.retryable is retryable


# --- 09 Empty input -----------------------------------------------------------------------------
def test_09_empty_input(tracker):
    result = run(tracker, b"")
    assert_stopped(result, ErrorCode.EMPTY_FILE, "rejected")
    assert result.content_hash is None and result.document_id is None
    assert tracker.outcome(result.ingestion_id) == result               # stored, not just returned


# --- 10 Corrupt file ----------------------------------------------------------------------------
@pytest.mark.parametrize("data,filename", [(f.corrupt_pdf(), "handbook.pdf"), (f.truncated_pdf(), "handbook.pdf"),
                                           (f.corrupt_docx(), "handbook.docx")])
def test_10_corrupt_file(tracker, data, filename):
    result = run(tracker, data, f.request(filename=filename))
    assert_stopped(result, ErrorCode.CORRUPTED_FILE, "failed")
    assert result.message == "The file is damaged and cannot be read"


# --- 11 Encrypted file --------------------------------------------------------------------------
@pytest.mark.parametrize("data,filename", [(f.encrypted_pdf(), "handbook.pdf"),
                                           (f.encrypted_docx(), "handbook.docx")])
def test_11_encrypted_file(tracker, data, filename):
    assert_stopped(run(tracker, data, f.request(filename=filename)), ErrorCode.ENCRYPTED_FILE, "rejected")


# --- 12 Unsupported type ------------------------------------------------------------------------
@pytest.mark.parametrize("data,filename", [(f.png_bytes(), "scan.png"), (f.legacy_doc(), "old.doc"),
                                           (f.zip_not_docx(), "archive.zip"),
                                           (f.png_bytes(), "renamed.pdf")])       # the name does not help
def test_12_unsupported_type(tracker, data, filename):
    result = run(tracker, data, f.request(filename=filename))
    assert_stopped(result, ErrorCode.UNSUPPORTED_FORMAT, "rejected")
    assert result.content_hash is None                                       # rejected before parsing


# --- 13 Oversized file --------------------------------------------------------------------------
def test_13_oversized_file(tracker):
    data = io.BytesIO(b"%PDF-1.7\n" + b"0" * (1024 * 1024))                 # just over 1 MB
    result = run(tracker, data, max_file_size_mb=1)
    assert_stopped(result, ErrorCode.FILE_TOO_LARGE, "rejected")
    assert result.content_hash is None


def test_13_file_at_the_limit_is_accepted(tracker):
    data = f.TXT + b"." * (1024 * 1024 - len(f.TXT))                        # exactly 1 MB
    assert isinstance(run(tracker, data, f.request(filename="policy.txt"), max_file_size_mb=1), Job)


# --- 14 Duplicate upload ------------------------------------------------------------------------
def test_14_duplicate_upload(tracker):
    pdf = f.text_pdf(["Paid leave is 20 days per year."])
    first = run(tracker, pdf)
    finish_ok(tracker, first)
    results = [run(tracker, pdf) for _ in range(4)]
    for result in results:
        assert_stopped(result, ErrorCode.DUPLICATE_DOCUMENT, "duplicate")
        assert result.existing.document_id == first.document_id == "DOC001"
        assert result.existing.document_version == "v1"
    assert len(tracker.attempts()) == 5                    # five uploads recorded, one processed copy
    assert [a["status"] for a in tracker.attempts()] == ["completed"] + ["duplicate"] * 4
    assert tracker.latest_version("DOC001").status == "completed"


def test_14_same_bytes_after_a_failure_are_processed_again(tracker):
    pdf = f.text_pdf(["Paid leave is 20 days per year."])
    first = run(tracker, pdf)
    tracker.finish(first.ingestion_id, "failed")
    again = run(tracker, pdf)
    assert isinstance(again, Job)
    assert (again.document_id, again.version, again.version_action) == ("DOC001", 1, "new")


def test_14_same_bytes_under_new_masking_rules_are_processed_again(tracker):
    pdf = f.text_pdf(["Paid leave is 20 days per year."])
    finish_ok(tracker, run(tracker, pdf))
    again = run(tracker, pdf, redaction_policy_version="redact-v2")
    assert isinstance(again, Job) and again.version == 1


# --- 15 Updated revision ------------------------------------------------------------------------
def test_15_updated_revision(tracker):
    v1 = run(tracker, f.text_pdf(["Paid leave is 15 days per year."]))
    finish_ok(tracker, v1)
    v2 = run(tracker, f.text_pdf(["Paid leave is 20 days per year."]))
    assert isinstance(v2, Job)
    assert v2.document_id == v1.document_id
    assert (v2.version, v2.version_action, v2.previous_version) == (2, "revision", "v1")
    assert v2.content_hash != v1.content_hash
    assert (v1.version_action, v1.previous_version) == ("new", None)


# --- 19 Same bytes, two tenants -----------------------------------------------------------------
def test_19_same_bytes_two_tenants(tracker):
    pdf = f.text_pdf(["Paid leave is 20 days per year."])
    acme = run(tracker, pdf, f.request(tenant_id="TENANT_ACME"))
    finish_ok(tracker, acme)
    globex = run(tracker, pdf, f.request(tenant_id="TENANT_GLOBEX"))
    assert isinstance(globex, Job), "another tenant's upload is never a duplicate"
    assert acme.content_hash == globex.content_hash
    assert acme.document_id != globex.document_id
    assert (globex.version, globex.version_action) == (1, "new")
    assert {a["tenant_id"] for a in tracker.attempts("TENANT_GLOBEX")} == {"TENANT_GLOBEX"}


# --- 20 Missing or unverified access context ----------------------------------------------------
class MustNotBeRead(io.RawIOBase):
    def read(self, n=-1):
        raise AssertionError("the file was read before the access context was checked")


@pytest.mark.parametrize("req,code", [
    (f.request(tenant_id=None, sign=False), ErrorCode.MISSING_ACCESS_CONTEXT),
    (f.request(access_context={}, sign=False), ErrorCode.MISSING_ACCESS_CONTEXT),
    (f.request(sign=False), ErrorCode.UNVERIFIED_ACCESS_CONTEXT),
    (f.request(key="someone-elses-key"), ErrorCode.UNVERIFIED_ACCESS_CONTEXT),
])
def test_20_missing_or_unverified_context(tracker, req, code):
    result = ingest(MustNotBeRead(), req, f.settings(), tracker)
    assert_stopped(result, code, "rejected")
    assert result.document_id is None and result.content_hash is None


def test_20_uploader_cannot_edit_a_signed_context(tracker):
    signed = f.request()
    for edit in ({"access_context": dict(f.ACCESS, allowed_groups=["all-employees", "executives"])},
                 {"tenant_id": "TENANT_GLOBEX"},
                 {"source_ref": "hr-portal://documents/9999"}):
        tampered = signed.model_copy(update=edit)
        result = ingest(MustNotBeRead(), tampered, f.settings(), tracker)
        assert_stopped(result, ErrorCode.UNVERIFIED_ACCESS_CONTEXT, "rejected")


# --- Valid files pass intake --------------------------------------------------------------------
@pytest.mark.parametrize("data,filename,source_type", [
    (f.text_pdf(["one", "two"]), "handbook.pdf", "pdf"), (f.docx_bytes(), "handbook.docx", "docx"),
    (f.TXT, "policy.txt", "txt"), (f.CSV, "leave.csv", "csv"), (f.HTML, "leave.html", "html"),
])
def test_valid_files_pass_intake(tracker, data, filename, source_type):
    job = run(tracker, data, f.request(filename=filename))
    assert isinstance(job, Job)
    assert job.validated.source_type == source_type
    assert job.content_hash.startswith("sha256:") and job.document_id == "DOC001"


# --- Logs ---------------------------------------------------------------------------------------
def test_logs_hold_no_content_or_filename(tracker, caplog):
    canary_text = "CANARY-7d1f salary of Priya Sharma"
    with caplog.at_level(logging.INFO, logger="component_a"):
        record = ingest(canary_text.encode(), f.request(filename="CANARY-salary-review.txt"), f.settings(), tracker)
        stopped = run(tracker, b"", f.request(filename="CANARY-salary-review.txt"))
    lines = [json.loads(r.getMessage()) for r in caplog.records if r.name == "component_a"]
    assert [(e["stage"], e["status"]) for e in lines] == [(name, "ok") for name, _ in STAGES] + [("receive", "rejected")]
    assert lines[1]["document_id"] == record.document_id and lines[-1]["error_code"] == "EMPTY_FILE"
    assert (lines[4]["page_count"], lines[4]["pages_processed"]) == (1, 1)
    assert all(e["trace_id"] in (record.trace_id, stopped.trace_id) for e in lines)
    assert "CANARY" not in caplog.text and "Priya" not in caplog.text
