"""M1 unit tests: enrich(A record, manifest). Adapter rules are in test_component_a_adapter.py."""

import pytest

from component_b.adapters import from_component_a  # noqa: F401  (M1 builds on it)
from component_b.config import AdapterConfig
from component_b.contracts import DocumentState, ErrorCode, TrustLevel
from component_b.errors import BException
from component_b.metadata import doc_type_from_path, enrich
from tests.component_b.helpers import H, P, a_record, default_manifest, load_fixture


def expect_error(record, manifest, code, state=None, config=None):
    with pytest.raises(BException) as exc:
        enrich(record, manifest, *([config] if config else []))
    err = exc.value.error
    assert err.error_code == code
    assert err.retryable is False
    assert err.stage == "A_adapter"
    assert err.document_id == record.document_id
    assert err.resulting_state == state
    return err


def test_happy_path_handbook_pdf():
    record, manifest = load_fixture("handbook_pdf")
    e = enrich(record, manifest)
    assert e.title == "Employee Handbook 2026"  # A's title
    assert e.doc_type == "policy"  # folder rule on /hr/policies/*
    assert e.tenant_id == "TENANT_ACME" and e.trace_id == record.trace_id
    assert e.trust_level is TrustLevel.APPROVED
    assert e.access_control == ["group:all-employees"]
    assert (e.page_count, e.section_count) == (2, 3)
    assert e.flags == []


def test_input_not_mutated():
    record, manifest = load_fixture("handbook_pdf")
    before = (record.model_dump(), manifest.model_dump())
    enrich(record, manifest)
    assert (record.model_dump(), manifest.model_dump()) == before


def test_upstream_and_security_errors_are_surfaced():
    record, manifest = load_fixture("handbook_pdf")
    expect_error(
        record.model_copy(update={"processing_status": "partial"}),
        manifest,
        ErrorCode.B_UPSTREAM_INCOMPLETE,
    )
    expect_error(
        record.model_copy(update={"security_status": "failed"}),
        manifest,
        ErrorCode.B_SECURITY_NOT_PASSED,
    )


def test_accept_partial_flag_flows_through_and_is_flagged():
    record, manifest = load_fixture("partial")
    expect_error(record, manifest, ErrorCode.B_UPSTREAM_INCOMPLETE)
    e = enrich(record, manifest, AdapterConfig(accept_partial=True))
    assert "partial_input" in e.flags


def test_empty_acl_quarantines():
    record, manifest = load_fixture("handbook_pdf")
    expect_error(
        record,
        manifest.model_copy(update={"access_control": []}),
        ErrorCode.B_ACL_MISSING,
        DocumentState.QUARANTINED,
    )


def test_unknown_trust_level_quarantines():
    record, manifest = load_fixture("handbook_pdf")
    expect_error(
        record,
        manifest.model_copy(update={"trust_level": "top_secret"}),
        ErrorCode.B_METADATA_INVALID,
        DocumentState.QUARANTINED,
    )


def test_acl_is_checked_before_trust_level():
    record, manifest = load_fixture("handbook_pdf")
    bad = manifest.model_copy(update={"access_control": [], "trust_level": "nope"})
    expect_error(record, bad, ErrorCode.B_ACL_MISSING, DocumentState.QUARANTINED)


@pytest.mark.parametrize("level", list(TrustLevel))
def test_every_trust_level_accepted(level):
    record, manifest = load_fixture("handbook_pdf")
    assert (
        enrich(record, manifest.model_copy(update={"trust_level": level.value})).trust_level
        is level
    )


def test_doc_type_manifest_wins_over_folder_rule():
    record, manifest = load_fixture("handbook_pdf")
    assert (
        enrich(record, manifest.model_copy(update={"doc_type": "handbook"})).doc_type == "handbook"
    )


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/hr/policies/leave.pdf", "policy"),
        ("/HR/Policies/Leave.pdf", "policy"),
        ("\\hr\\policies\\leave.pdf", "policy"),
        ("/finance/policies/travel.pdf", "policy"),
        ("/ops/sops/deploy.pdf", "sop"),
        ("/random/file.pdf", None),
    ],
)
def test_folder_rule_table(path, expected):
    assert doc_type_from_path(path) == expected


def test_doc_type_unknown_is_allowed_but_flagged():
    e = enrich(*load_fixture("pay_txt"))
    assert e.doc_type == "unknown"
    assert {"doc_type_unknown", "effective_date_missing"} <= set(e.flags)


def test_no_source_path_and_no_doc_type_is_unknown():
    e = enrich(a_record([[P("x")]]), default_manifest(doc_type=None, source_path=None))
    assert e.doc_type == "unknown"


def test_title_prefers_a_then_first_h1_then_file_name_then_path_then_id():
    pages = [[H(2, "Sub"), P("x"), H(1, "Main Title"), P("y")]]
    m = default_manifest(filename="file.pdf", source_path="/a/b/path.pdf")
    assert enrich(a_record(pages, title="From A"), m).title == "From A"
    assert enrich(a_record(pages, title=None), m).title == "Main Title"
    no_h1 = [[H(2, "Sub"), P("x")]]
    assert enrich(a_record(no_h1, title=None), m).title == "file.pdf"
    assert (
        enrich(a_record(no_h1, title=None), default_manifest(source_path="/a/b/path.pdf")).title
        == "path.pdf"
    )
    assert enrich(a_record(no_h1, title=None), default_manifest(source_path=None)).title == "D1"


def test_first_h1_is_by_document_position():
    pages = [[H(1, "First"), P("x")], [H(1, "Second"), P("y")]]
    assert enrich(a_record(pages, title=None), default_manifest()).title == "First"


def test_blank_a_title_falls_through():
    e = enrich(a_record([[H(1, "Heading One"), P("x")]], title="  "), default_manifest())
    assert e.title == "Heading One"
