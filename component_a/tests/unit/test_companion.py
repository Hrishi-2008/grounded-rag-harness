"""Companion records v1 and the coordinate rules behind them."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.parsers.csv_parser import parse_csv
from app.parsers.pdf_parser import parse_pdf
from app.processing.tables import make_table
from app.schemas.companion import IntakeNotice, Receipt, Representation, canonical_json, digest
from app.schemas.output import Location
from tests.fixtures import synthetic as f

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
sys.path.insert(0, str(CONTRACTS))
import a_contract  # noqa: E402

HASH = "sha256:" + "a" * 64


def rep(**changes) -> dict:
    base = {"representation_id": "rep-" + "1" * 32, "generation": 1, "representation_action": "new",
            "supersedes": None, "tenant_id": "TENANT_ACME", "document_id": "DOC001", "document_version": "v1",
            "ingestion_id": "ING-1", "content_hash": HASH, "protected_digest": HASH, "access_digest": HASH,
            "policy_version": "sec-v1|redact-v2", "extractor_version": "component-a/1.1.0",
            "lineage_ref": "hr-portal:hr-portal://documents/1", "processing_status": "completed",
            "released_at": datetime(2026, 1, 1, tzinfo=timezone.utc)}
    return base | changes


def test_a_first_generation_is_new_and_supersedes_nothing():
    Representation(**rep())
    Representation(**rep(generation=2, representation_action="reprocess", supersedes="rep-" + "2" * 32))
    for bad in (rep(representation_action="reprocess"), rep(supersedes="rep-" + "2" * 32),
                rep(generation=2, representation_action="new", supersedes="rep-" + "2" * 32),
                rep(generation=2, representation_action="revision"),
                rep(generation=2, representation_action="reprocess", supersedes="rep-" + "1" * 32),
                rep(warning_codes=["LOW_OCR_CONFIDENCE", "EXTERNAL_LINK"]),
                rep(representation_id="trace-123"), rep(extra_field=1)):
        with pytest.raises(ValidationError):
            Representation(**bad)


def test_notices_and_receipts_hold_codes_only():
    IntakeNotice(ingestion_id="ING-1", trace_id="T", status="held")
    with pytest.raises(ValidationError):
        IntakeNotice(ingestion_id="ING-1", trace_id="T", status="held", error_code="OCR_FAILED")
    with pytest.raises(ValidationError):
        IntakeNotice(ingestion_id="ING-1", trace_id="T", status="failed")            # needs its code
    with pytest.raises(ValidationError):
        IntakeNotice(ingestion_id="ING-1", trace_id="T", status="failed", error_code="OCR_FAILED",
                     existing_representation_id="rep-" + "1" * 32)                  # duplicates only
    with pytest.raises(ValidationError):
        IntakeNotice(ingestion_id="ING-1", trace_id="T", status="held", indexable=True)
    Receipt(representation_id="rep-" + "1" * 32, tenant_id="T", status="failed", error_code="INDEX_TIMEOUT")
    with pytest.raises(ValidationError):
        Receipt(representation_id="rep-" + "1" * 32, tenant_id="T", status="activated", error_code="has spaces")


def test_the_stdlib_contract_computes_the_same_digests():
    value = {"b": [1, "é", None], "a": {"z": "\u2014", "y": True}}
    assert a_contract.canonical_json(value) == canonical_json(value) == \
        '{"a":{"y":true,"z":"—"},"b":[1,"é",null]}'.encode("utf-8")
    assert a_contract.digest(value) == digest(value)
    for name in (a_contract.REPRESENTATION_SCHEMA, a_contract.DELIVERY_SCHEMA, a_contract.NOTICE_SCHEMA,
                 a_contract.RECEIPT_SCHEMA):
        assert name.startswith("component-a.") and name.endswith("/1")


def test_compare_tells_duplicates_newer_and_stale_apart():
    one, two = rep(), rep(representation_id="rep-" + "2" * 32, generation=2, representation_action="reprocess",
                          supersedes="rep-" + "1" * 32)
    assert a_contract.compare(one, None) == "first"
    assert a_contract.compare(one, one) == "duplicate"
    assert a_contract.compare(two, one) == "newer" and a_contract.compare(one, two) == "stale"
    with pytest.raises(ValueError):
        a_contract.compare(rep(document_id="DOC002"), one)


def test_exported_handoff_files_match_their_schemas_and_bind():
    folder = CONTRACTS / "handoff"
    names = sorted(p.stem for p in folder.glob("*.json"))
    assert names == ["delivery_access_changed", "delivery_csv", "delivery_new", "notice_duplicate",
                     "notice_failed", "notice_held", "notice_quarantined", "notice_rejected", "receipt_activated"]
    from app.schemas.companion import Delivery
    for path in folder.glob("delivery_*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        Delivery.model_validate(data)
        assert a_contract.delivery_problems(data) == [], path.name
    for path in folder.glob("notice_*.json"):
        assert IntakeNotice.model_validate_json(path.read_text(encoding="utf-8")).indexable is False


# --- Coordinates -----------------------------------------------------------------------------
def test_tables_keep_blank_rows_inside_the_data():
    table = make_table("t1", [["", ""], ["A", "B"], ["", None], ["1", "2"], ["", ""], ["3", ""], [None, ""]],
                       None, Location(kind="paragraphs", start=1, end=1), [])
    assert table.headers == ["A", "B"]
    assert table.rows == [["1", "2"], ["", ""], ["3", ""]]          # leading and trailing blanks dropped
    assert make_table("t1", [["", None]], None, Location(kind="paragraphs", start=1, end=1), []) is None


def test_csv_rows_map_exactly_to_records():
    parsed = parse_csv(f.CSV_WITH_BLANK_ROWS, f.settings())
    table = parsed.tables[0]
    records = {3: "Intern", 4: "", 5: "Associate", 6: "Manager"}
    assert table.location.start == 3 and table.location.end == 6
    assert {table.location.start + i: row[0] for i, row in enumerate(table.rows)} == records
    small = parse_csv(f.CSV_WITH_BLANK_ROWS, f.settings(table_rows_per_block=2)).pages[0].blocks
    assert [(b.location.start, b.location.end) for b in small] == [(3, 4), (5, 6)]


def test_pdf_page_labels_are_the_files_own_or_none():
    labelled = parse_pdf(f.labelled_pdf(), f.settings()).pages
    assert [(p.page_number, p.page_label) for p in labelled] == [(1, "i"), (2, "1"), (3, "2")]
    plain = parse_pdf(f.text_pdf(["One.", "Two."]), f.settings()).pages
    assert [(p.page_number, p.page_label) for p in plain] == [(1, None), (2, None)]


def test_page_text_is_its_blocks_joined_by_blank_lines():
    for page in parse_pdf(f.handbook_pdf(), f.settings()).pages:
        assert page.text == "\n\n".join(b.text for b in page.blocks)
