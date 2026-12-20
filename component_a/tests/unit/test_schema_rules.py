"""Each guarantee in contract v1.0 is enforced by the schema: break it and validation fails."""
import copy

import pytest
from pydantic import ValidationError

from app.schemas import IngestionRequest, NormalizedDocument, OutcomeRecord
from app.schemas.examples import failed, partial, redacted


def doc_data():
    return redacted().model_dump(mode="json")


def breaks(data, message_part):
    with pytest.raises(ValidationError) as e:
        NormalizedDocument.model_validate(data)
    assert message_part in str(e.value)


def test_page_text_must_match_blocks():
    d = doc_data()
    d["pages"][1]["text"] = "something else"
    breaks(d, "page text must equal its blocks")


def test_block_ids_unique():
    d = doc_data()
    d["pages"][1]["blocks"][0]["block_id"] = "p1-b1"
    breaks(d, "must be unique")


def test_table_block_needs_known_table():
    d = doc_data()
    d["pages"][1]["blocks"][2]["table_id"] = "t9"
    breaks(d, "unknown tables")


def test_table_rows_match_headers():
    d = doc_data()
    d["tables"][0]["rows"][0] = ["Intern"]
    breaks(d, "one cell per header")


def test_page_count_and_order():
    d = doc_data()
    d["page_count"] = 12
    breaks(d, "page_count")
    d = doc_data()
    d["pages"][1]["page_number"] = 7
    breaks(d, "real page numbers")


def test_non_pdf_uses_locations_not_page_numbers():
    d = doc_data()
    d["source_type"] = "docx"
    breaks(d, "page_number null")


def test_versions():
    d = doc_data()
    d["previous_version"] = None
    breaks(d, "lower previous_version")
    d = doc_data()
    d["version_action"] = "new"
    breaks(d, "new document is v1")


def test_hash_format():
    d = doc_data()
    d["content_hash"] = "example-hash"
    breaks(d, "content_hash")


def test_completed_cannot_hide_a_failed_page():
    d = partial().model_dump(mode="json")
    d["processing_status"] = "completed"
    breaks(d, "cannot be completed")


def test_partial_must_say_what_is_missing():
    d = doc_data()
    d["processing_status"] = "partial"
    breaks(d, "must say what is missing")


def test_failed_pages_must_match():
    d = partial().model_dump(mode="json")
    d["failed_pages"] = []
    breaks(d, "failed_pages")


def test_redaction_summary_rules():
    d = doc_data()
    d["redaction_summary"] = {}
    breaks(d, "redaction_summary")


def test_only_page_level_error_codes():
    d = partial().model_dump(mode="json")
    d["errors"][0]["code"] = "SCAN_FAILED"
    breaks(d, "not a page-level error")


def test_extra_fields_are_refused():
    d = doc_data()
    d["sections"] = ["4.2 Leave Policy"]                 # the old v0 field
    breaks(d, "Extra inputs are not permitted")


def test_html_location_needs_ref():
    d = doc_data()
    d["source_type"] = "html"
    for i, page in enumerate(d["pages"]):
        page["page_number"] = None
        page["location"] = {"kind": "html_element", "ref": None}
    breaks(d, "html_element location needs ref")


def test_no_usable_page_is_not_a_document():
    d = partial().model_dump(mode="json")
    for page in d["pages"]:
        page.update(status="failed", text="", blocks=[])
    d["failed_pages"] = [1, 2, 3]
    breaks(d, "outcome record")


def test_outcome_record_rules():
    good = failed().model_dump(mode="json")
    for change, part in [({"processing_status": "rejected"}, "processing_status failed"),
                         ({"retryable": False}, "retryable=True"),
                         ({"attempt": 4}, "max_attempts"),
                         ({"error_code": "DUPLICATE_DOCUMENT", "processing_status": "duplicate", "retryable": False},
                          "existing is required")]:
        bad = {**copy.deepcopy(good), **change}
        with pytest.raises(ValidationError) as e:
            OutcomeRecord.model_validate(bad)
        assert part in str(e.value)
    dup = {**good, "error_code": "DUPLICATE_DOCUMENT", "processing_status": "duplicate", "retryable": False,
           "existing": {"document_id": "DOC004", "document_version": "v1"}}
    OutcomeRecord.model_validate(dup)


def test_request_allows_stage_01_to_answer_missing_context():
    req = IngestionRequest(filename="a.pdf", source_id="hr-portal", source_ref="hr-portal://documents/1")
    assert req.tenant_id is None and req.context_signature is None
    with pytest.raises(ValidationError):
        IngestionRequest(filename="a.pdf", source_id="hr-portal", source_ref="x", uploader_groups=["admins"])
