"""The four synthetic sample records sent to B in Phase 1. All content is invented test data."""
import hashlib
from datetime import datetime, timezone

from app.schemas.errors import OutcomeRecord
from app.schemas.output import NormalizedDocument

ACCESS = {"supplied_by": "hr-portal", "visibility": "internal", "allowed_groups": ["all-employees"]}
WHEN = datetime(2026, 12, 20, 6, 15, tzinfo=timezone.utc)


def _hash(label: str) -> str:
    return "sha256:" + hashlib.sha256(label.encode()).hexdigest()


def _provenance(source_ref: str, extractors: dict) -> dict:
    return {
        "source_id": "hr-portal", "source_ref": source_ref, "ingested_at": WHEN,
        "pipeline_version": "component-a/0.1.0", "extractors": extractors,
        "security_policy_version": "sec-v1", "redaction_policy_version": "redact-v1",
    }


def _page(number, blocks, status="ok", method="native"):
    return {
        "page_number": number, "page_label": str(number),
        "location": {"kind": "page", "start": number, "end": number},
        "status": status, "extraction_method": method,
        "text": "\n\n".join(b["text"] for b in blocks), "blocks": blocks,
    }


BENEFITS = ["4 Employee Benefits"]
LEAVE = ["4 Employee Benefits", "4.2 Leave Policy"]
LEAVE_TABLE_TEXT = "Employee level: Intern | Annual leave: 10 days\nEmployee level: Associate | Annual leave: 20 days"


def completed() -> NormalizedDocument:
    """A TXT note with no personal data: no pages, so page_number is null and lines locate the text."""
    blocks = [
        {"block_id": "s1-b1", "type": "heading", "level": 1, "text": "Holiday calendar 2027",
         "heading_path": ["Holiday calendar 2027"], "location": {"kind": "lines", "start": 1, "end": 1}},
        {"block_id": "s1-b2", "type": "paragraph",
         "text": "The office is closed on 26 January and 15 August. Requests for leave go through the HR portal.",
         "heading_path": ["Holiday calendar 2027"], "location": {"kind": "lines", "start": 3, "end": 4}},
    ]
    return NormalizedDocument.model_validate({
        "ingestion_id": "ING-20261220-0101", "trace_id": "TRACE-0101",
        "document_id": "DOC002", "document_version": "v1", "version_action": "new",
        "content_hash": _hash("synthetic holiday calendar v1"),
        "tenant_id": "TENANT_ACME", "source_type": "txt", "mime_type": "text/plain",
        "title": "Holiday calendar 2027", "language": "en", "page_count": 1,
        "provenance": _provenance("hr-portal://documents/5102", {"txt": "python-3.11"}),
        "access_context": ACCESS,
        "pages": [{"page_number": None, "page_label": None,
                   "location": {"kind": "lines", "start": 1, "end": 4},
                   "status": "ok", "extraction_method": "native",
                   "text": "\n\n".join(b["text"] for b in blocks), "blocks": blocks}],
        "processing_status": "completed", "security_status": "passed",
        "redaction_status": "not_required",
    })


def redacted() -> NormalizedDocument:
    """A two-page PDF revision with a masked name and email and a leave table."""
    pages = [
        _page(1, [
            {"block_id": "p1-b1", "type": "heading", "level": 1, "text": "4 Employee Benefits",
             "heading_path": BENEFITS},
            {"block_id": "p1-b2", "type": "paragraph",
             "text": "This section describes leave, insurance and learning benefits.", "heading_path": BENEFITS},
        ]),
        _page(2, [
            {"block_id": "p2-b1", "type": "heading", "level": 2, "text": "4.2 Leave Policy", "heading_path": LEAVE},
            {"block_id": "p2-b2", "type": "paragraph",
             "text": "Paid leave is 20 days. Contact [PERSON] at [EMAIL].", "heading_path": LEAVE},
            {"block_id": "p2-b3", "type": "table", "table_id": "t1", "text": LEAVE_TABLE_TEXT, "heading_path": LEAVE},
        ]),
    ]
    return NormalizedDocument.model_validate({
        "ingestion_id": "ING-20261220-0102", "trace_id": "TRACE-0102",
        "document_id": "DOC001", "document_version": "v2", "version_action": "revision",
        "previous_version": "v1", "content_hash": _hash("synthetic employee handbook v2"),
        "tenant_id": "TENANT_ACME", "source_type": "pdf", "mime_type": "application/pdf",
        "title": "Employee Handbook 2026", "language": "en", "page_count": 2,
        "provenance": _provenance("hr-portal://documents/4821",
                                  {"pdf": "pdfplumber-0.11", "render": "pypdfium2-5", "ocr": "tesseract-5"}),
        "access_context": ACCESS, "pages": pages,
        "tables": [{"table_id": "t1", "page_number": 2, "location": {"kind": "page", "start": 2, "end": 2},
                    "heading_path": LEAVE, "headers": ["Employee level", "Annual leave"],
                    "rows": [["Intern", "10 days"], ["Associate", "20 days"]]}],
        "processing_status": "completed", "security_status": "passed",
        "redaction_status": "applied", "redaction_summary": {"PERSON": 1, "EMAIL": 1},
    })


def partial() -> NormalizedDocument:
    """A three-page PDF: page 2 failed OCR, page 3 is a mixed page whose image may hold extra text."""
    pages = [
        _page(1, [
            {"block_id": "p1-b1", "type": "heading", "level": 1, "text": "Travel policy", "heading_path": ["Travel policy"]},
            {"block_id": "p1-b2", "type": "paragraph", "text": "Economy class is used for trips under six hours.",
             "heading_path": ["Travel policy"]},
        ]),
        _page(2, [], status="failed", method="ocr"),
        _page(3, [
            {"block_id": "p3-b1", "type": "paragraph", "text": "Daily allowances are listed in the chart below.",
             "heading_path": ["Travel policy"]},
        ]),
    ]
    return NormalizedDocument.model_validate({
        "ingestion_id": "ING-20261220-0103", "trace_id": "TRACE-0103",
        "document_id": "DOC003", "document_version": "v1", "version_action": "new",
        "content_hash": _hash("synthetic travel policy v1"),
        "tenant_id": "TENANT_ACME", "source_type": "pdf", "mime_type": "application/pdf",
        "title": "Travel policy", "language": "en", "page_count": 3,
        "provenance": _provenance("hr-portal://documents/6230",
                                  {"pdf": "pdfplumber-0.11", "render": "pypdfium2-5", "ocr": "tesseract-5"}),
        "access_context": ACCESS, "pages": pages,
        "processing_status": "partial", "security_status": "passed", "redaction_status": "not_required",
        "failed_pages": [2],
        "warnings": [{"code": "IMAGE_TEXT_MAY_BE_MISSING", "page_number": 3,
                      "message": "Page 3 has an image whose text was not extracted"}],
        "errors": [{"code": "OCR_FAILED", "page_number": 2, "message": "Unable to read page 2"}],
    })


def failed() -> OutcomeRecord:
    """A job held because a checker timed out. This never reaches B."""
    return OutcomeRecord.model_validate({
        "ingestion_id": "ING-20261220-0104", "trace_id": "TRACE-0104",
        "tenant_id": "TENANT_ACME", "document_id": "DOC004", "document_version": None,
        "content_hash": _hash("synthetic expense form v1"),
        "processing_status": "failed", "error_code": "SCAN_FAILED",
        "message": "Risk checker timed out", "failed_pages": [], "retryable": True,
        "attempt": 1, "max_attempts": 3,
    })


SAMPLES = {"completed": completed, "redacted": redacted, "partial": partial, "failed": failed}
