"""The handoff to B: one Delivery for each released record, an IntakeNotice for everything else.

Covers the integration audit's tests for A: blocked jobs deliver nothing; duplicates point to the
artifact already sent; the same bytes reprocessed after a policy or access change get a new
representation that cannot be confused with the old one; tenants stay apart; records round-trip
exactly; a missing receipt is answered by redelivery, never by ingesting again; logs hold no content.
"""
import json
import logging
import sys
from pathlib import Path

import pytest

from app import pipeline
from app.handoff import acknowledge, delivery_for, handoff, redeliver
from app.pipeline import HeldRecord, ingest
from app.schemas.companion import Delivery, IntakeNotice, Receipt, protected_digest
from app.schemas.errors import ErrorCode, OutcomeRecord, WarningCode
from app.schemas.output import NormalizedDocument
from scripts.export_pipeline_records import FILES
from tests.fixtures import synthetic as f

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "contracts"))
from a_contract import compare, delivery_problems  # noqa: E402  the stdlib-only copy B can use

NARROWER = {**f.ACCESS, "allowed_groups": ["hr"]}


def send(tracker, data, filename="handbook.pdf", settings=None, **request):
    result = ingest(data, f.request(filename=filename, **request), settings or f.settings(), tracker)
    return result, handoff(result, tracker)


def released(tracker) -> int:
    return tracker.db.execute("SELECT COUNT(*) FROM representations").fetchone()[0]


# --- Released records ------------------------------------------------------------------------
@pytest.mark.parametrize("name,filename,build", FILES, ids=[n for n, *_ in FILES])
def test_the_seven_exported_records_round_trip_as_deliveries(tracker, name, filename, build):
    result, delivery = send(tracker, build(), filename, source_ref=f"hr-portal://documents/{name}")
    assert isinstance(result, NormalizedDocument) and isinstance(delivery, Delivery)
    assert delivery.document == result                              # exactly what A stored
    text = delivery.model_dump_json()
    assert Delivery.model_validate_json(text) == delivery           # A's own reader
    assert delivery_problems(json.loads(text)) == []               # the stdlib reader B can use
    rep = delivery.representation
    assert (rep.generation, rep.representation_action, rep.supersedes) == (1, "new", None)
    assert rep.content_hash == result.content_hash and rep.protected_digest == protected_digest(result)
    assert rep.lineage_ref == f"{f.SOURCE_ID}:hr-portal://documents/{name}"


def test_unicode_and_csv_text_survive_serialization_exactly(tracker):
    _, txt = send(tracker, f.UNICODE_TXT, "pay.txt", source_ref="hr-portal://documents/pay")
    back = json.loads(txt.model_dump_json())["document"]
    assert [p["text"] for p in back["pages"]] == [p.text for p in txt.document.pages]
    _, csv = send(tracker, f.CSV_WITH_BLANK_ROWS, "leave.csv", source_ref="hr-portal://documents/leave")
    table = json.loads(csv.model_dump_json())["document"]["tables"][0]
    assert table["location"] == {"kind": "rows", "start": 3, "end": 6, "ref": None}
    assert table["rows"] == [["Intern", "10 days", ""], ["", "", ""],
                             ["Associate", "20 days", "Two lines: first, second"], ["Manager", "25 days", "\u2014"]]


def test_ocr_pages_keep_their_method_and_real_warning(tracker):
    settings = f.settings(ocr_min_confidence=100)                   # any real scan is below this
    _, delivery = send(tracker, f.scanned_pdf(), "scan.pdf", settings=settings)
    page = delivery.document.pages[0]
    assert page.extraction_method == "ocr" and page.page_label is None
    assert WarningCode.LOW_OCR_CONFIDENCE in delivery.representation.warning_codes
    warning = next(w for w in delivery.document.warnings if w.code is WarningCode.LOW_OCR_CONFIDENCE)
    assert not any(ch.isdigit() for ch in warning.message)          # no score is made up


def test_partial_records_carry_their_gaps_when_partial_delivery_is_on(tracker):
    _, delivery = send(tracker, f.failed_page_pdf(), "report.pdf", settings=f.settings(allow_partial_delivery=True))
    assert isinstance(delivery, Delivery)
    assert delivery.representation.processing_status == "partial" == delivery.document.processing_status
    assert delivery.document.failed_pages == [2] and delivery.document.errors


def test_merged_cells_are_named_in_the_descriptor(tracker):
    for i, (data, name) in enumerate([(f.merged_cell_docx(), "leave.docx"), (f.SPANNED_HTML, "leave.html"),
                                      (f.merged_cell_pdf(), "leave.pdf")]):
        _, delivery = send(tracker, data, name, source_ref=f"hr-portal://documents/merged-{i}")
        assert delivery.representation.merged_cell_tables == ["t1"], name
    _, plain = send(tracker, f.handbook_docx(), "handbook.docx", source_ref="hr-portal://documents/plain")
    assert plain.representation.merged_cell_tables == []


# --- Nothing else reaches the index ----------------------------------------------------------
def _broken_masking(*args):
    raise RuntimeError("masking engine crashed")


BLOCKED = [
    ("signature", f.handbook_pdf, "handbook.pdf", {"sign": False}, {}, "rejected"),
    ("missing context", f.handbook_pdf, "handbook.pdf", {"access_context": {}}, {}, "rejected"),
    ("held partial", f.failed_page_pdf, "report.pdf", {}, {}, "held"),
    ("quarantined", f.pdf_with_javascript, "form.pdf", {}, {}, "quarantined"),
    ("failed OCR", f.unreadable_scan_pdf, "scan.pdf", {}, {}, "failed"),
]


@pytest.mark.parametrize("label,build,filename,request_args,settings_args,status", BLOCKED,
                         ids=[b[0] for b in BLOCKED])
def test_blocked_jobs_deliver_nothing(tracker, label, build, filename, request_args, settings_args, status):
    result, notice = send(tracker, build(), filename, settings=f.settings(**settings_args), **request_args)
    assert isinstance(result, (HeldRecord, OutcomeRecord))
    assert isinstance(notice, IntakeNotice) and notice.status == status and notice.indexable is False
    assert released(tracker) == 0 and tracker.awaiting_receipt() == []
    with pytest.raises(ValueError):
        delivery_for(result.ingestion_id, tracker)


def test_failed_masking_delivers_nothing(tracker, monkeypatch):
    monkeypatch.setattr(pipeline, "protect", _broken_masking)
    result, notice = send(tracker, f.canary_docx(), "contacts.docx")
    assert notice.status == "failed" and notice.error_code is ErrorCode.REDACTION_FAILED
    assert released(tracker) == 0


def test_held_notice_keeps_pages_and_warnings(tracker):
    _, notice = send(tracker, f.failed_page_pdf(), "report.pdf")
    assert (notice.status, notice.error_code, notice.failed_pages) == ("held", None, [2])
    assert notice.tenant_id == "acme"


def test_a_tampered_delivery_cannot_be_built_or_read(tracker):
    _, delivery = send(tracker, f.canary_docx(), "contacts.docx")
    data = json.loads(delivery.model_dump_json())
    data["document"]["pages"][0]["blocks"][0]["text"] += " changed"
    data["document"]["pages"][0]["text"] = "\n\n".join(b["text"] for b in data["document"]["pages"][0]["blocks"])
    assert "protected_digest does not match the document" in delivery_problems(data)
    with pytest.raises(ValueError, match="protected_digest"):
        Delivery.model_validate(data)
    data = json.loads(delivery.model_dump_json())
    data["document"]["access_context"]["allowed_groups"] = ["everyone"]
    assert "access_digest does not match the document" in delivery_problems(data)


# --- Duplicates and reprocessing -------------------------------------------------------------
def test_a_duplicate_points_to_the_artifact_already_delivered(tracker):
    _, first = send(tracker, f.handbook_pdf())
    _, again = send(tracker, f.handbook_pdf(), "renamed copy.pdf")
    assert isinstance(again, IntakeNotice) and again.status == "duplicate"
    assert again.existing_representation_id == first.representation.representation_id
    assert released(tracker) == 1


def test_a_narrower_access_list_reprocesses_and_replaces_the_old_one(tracker):
    _, first = send(tracker, f.handbook_pdf())
    _, second = send(tracker, f.handbook_pdf(), access_context=NARROWER)
    old, new = first.representation, second.representation
    assert isinstance(second, Delivery), "a change in who may see a document is never a duplicate"
    assert (new.document_id, new.document_version, new.content_hash) == (old.document_id, "v1", old.content_hash)
    assert (new.generation, new.representation_action, new.supersedes) == (2, "reprocess", old.representation_id)
    assert new.access_digest != old.access_digest and new.representation_id != old.representation_id
    assert second.document.access_context["allowed_groups"] == ["hr"]
    assert compare(new.model_dump(mode="json"), old.model_dump(mode="json")) == "newer"
    assert compare(old.model_dump(mode="json"), new.model_dump(mode="json")) == "stale"
    with pytest.raises(ValueError, match="superseded"):
        redeliver(old.representation_id, tracker)                   # old access never goes back
    _, third = send(tracker, f.handbook_pdf(), "copy.pdf", access_context=NARROWER)
    assert third.status == "duplicate" and third.existing_representation_id == new.representation_id


def test_a_redaction_policy_change_gives_a_distinct_representation(tracker):
    data = f.canary_docx()                  # built once: a DOCX carries its build time, so rebuilding changes the bytes
    _, first = send(tracker, data, "contacts.docx")
    _, second = send(tracker, data, "contacts.docx", settings=f.settings(redaction_policy_version="redact-v4"))
    old, new = first.representation, second.representation
    assert (new.document_id, new.document_version, new.content_hash) == (old.document_id, old.document_version,
                                                                         old.content_hash)
    assert new.policy_version.endswith("|redact-v4") and new.policy_version != old.policy_version
    assert new.protected_digest != old.protected_digest and new.representation_action == "reprocess"
    assert delivery_problems({**json.loads(second.model_dump_json()),
                              "representation": old.model_dump(mode="json")}) != []   # old label, new text


def test_a_revision_is_a_new_version_and_a_new_generation(tracker):
    _, first = send(tracker, f.text_pdf(["Leave is 20 days."]))
    _, second = send(tracker, f.text_pdf(["Leave is 22 days."]))
    rep = second.representation
    assert (rep.document_version, rep.representation_action, rep.generation) == ("v2", "revision", 2)
    assert rep.supersedes == first.representation.representation_id


def test_tenants_with_the_same_source_ref_stay_apart(tracker):
    _, acme = send(tracker, f.handbook_pdf())
    _, globex = send(tracker, f.handbook_pdf(), tenant_id="globex")
    assert isinstance(globex, Delivery), "another tenant's upload is never a duplicate"
    assert acme.representation.document_id != globex.representation.document_id
    assert globex.representation.generation == 1 and globex.representation.tenant_id == "globex"
    with pytest.raises(ValueError):
        compare(globex.representation.model_dump(mode="json"), acme.representation.model_dump(mode="json"))


# --- Receipts and recovery -------------------------------------------------------------------
def test_a_timeout_is_answered_by_redelivery_not_reingestion(tracker):
    _, delivery = send(tracker, f.handbook_pdf())
    rep_id = delivery.representation.representation_id
    attempts = len(tracker.attempts())
    assert tracker.awaiting_receipt() == [rep_id]                   # B has not answered: a timeout
    assert redeliver(rep_id, tracker).model_dump_json() == delivery.model_dump_json()
    acknowledge({"representation_id": rep_id, "tenant_id": "acme", "status": "failed",
                 "error_code": "INDEX_TIMEOUT"}, tracker)
    assert tracker.awaiting_receipt() == [rep_id]                   # still to be sent again
    acknowledge(Receipt(representation_id=rep_id, tenant_id="acme", status="activated"), tracker)
    assert tracker.awaiting_receipt() == [] and tracker.receipt(rep_id).status == "activated"
    assert len(tracker.attempts()) == attempts                      # nothing was ingested again
    assert tracker.record(delivery.document.ingestion_id)[1] is True


def test_receipts_must_match_a_known_representation_and_tenant(tracker):
    _, delivery = send(tracker, f.handbook_pdf())
    rep_id = delivery.representation.representation_id
    with pytest.raises(ValueError, match="unknown"):
        acknowledge({"representation_id": "rep-" + "0" * 32, "tenant_id": "acme", "status": "activated"}, tracker)
    with pytest.raises(ValueError, match="tenant"):
        acknowledge({"representation_id": rep_id, "tenant_id": "globex", "status": "activated"}, tracker)
    with pytest.raises(ValueError):
        acknowledge({"representation_id": rep_id, "tenant_id": "acme", "status": "activated",
                     "error_code": "index said: Priya's record failed"}, tracker)   # content is never accepted


def test_only_the_current_representation_waits_for_a_receipt(tracker):
    send(tracker, f.handbook_pdf())
    _, second = send(tracker, f.handbook_pdf(), access_context=NARROWER)
    assert tracker.awaiting_receipt() == [second.representation.representation_id]


# --- Logs ------------------------------------------------------------------------------------
def test_handoff_logs_carry_ids_and_codes_only(tracker, caplog):
    caplog.set_level(logging.INFO, logger="component_a")
    data = f.canary_docx()
    _, delivery = send(tracker, data, "contacts.docx")
    send(tracker, data, "contacts again.docx")
    acknowledge({"representation_id": delivery.representation.representation_id, "tenant_id": "acme",
                 "status": "activated"}, tracker)
    text = caplog.text
    assert all(value not in text for value in f.CANARIES), "a protected value reached the logs"
    assert "contacts" not in text                                   # no filenames either
    events = [json.loads(r.getMessage()) for r in caplog.records]
    handoffs = [e for e in events if e["stage"] in ("handoff", "receipt")]
    assert [e["status"] for e in handoffs] == ["delivered", "notice_duplicate", "activated"]
    assert all(e.get("representation_id") == delivery.representation.representation_id for e in handoffs)


# --- v1.2: tenant and group format ------------------------------------------------------------
def test_tenant_spellings_are_one_tenant(tracker):
    _, first = send(tracker, f.handbook_pdf(), tenant_id="ACME")
    assert first.document.tenant_id == "acme" == first.representation.tenant_id
    _, again = send(tracker, f.handbook_pdf(), "copy.pdf", tenant_id="acme")
    assert again.status == "duplicate" and again.existing_representation_id == first.representation.representation_id


def test_group_format_follows_the_setting(tracker):
    prefixed = {**f.ACCESS, "allowed_groups": ["group:hr"]}
    _, notice = send(tracker, f.handbook_pdf(), access_context=prefixed)
    assert (notice.status, notice.error_code) == ("rejected", ErrorCode.UNVERIFIED_ACCESS_CONTEXT)
    assert released(tracker) == 0
    _, delivery = send(tracker, f.handbook_pdf(), settings=f.settings(principal_format="canonical"),
                       access_context=prefixed)
    assert isinstance(delivery, Delivery) and delivery.document.access_context["allowed_groups"] == ["group:hr"]
