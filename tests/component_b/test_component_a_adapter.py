"""Adapter tests: A's real records through from_component_a (docs/component_b.md,
"Integration with Component A")."""

import filecmp
import json
from pathlib import Path

import pytest

from component_b.a_schema import PageWarning, WarningCode
from component_b.adapters import from_component_a, load_component_a
from component_b.config import AdapterConfig
from component_b.contracts import DocumentState, ErrorCode
from component_b.errors import BException
from tests.component_b.helpers import (
    ACCEPTED,
    FIXTURES,
    NON_PDF,
    TBL,
    H,
    P,
    a_record,
    default_manifest,
    load_a,
    load_fixture,
    load_manifest,
    load_raw,
)

A_ROOT = Path(__file__).resolve().parents[2] / "component_a"

A_SOURCED = [
    ("pipeline", n)
    for n in (
        "handbook_pdf handbook_docx handbook_html pay_txt leave_csv scanned_pdf "
        "contacts_redacted_docx"
    ).split()
] + [("samples", n) for n in "completed redacted partial failed".split()]


def code_of(fn, *args, **kwargs):
    with pytest.raises(BException) as exc:
        fn(*args, **kwargs)
    return exc.value.error


# ---- fixtures ------------------------------------------------------------------------


@pytest.mark.parametrize(("folder", "name"), A_SOURCED)
def test_fixture_is_an_exact_copy_of_a(folder, name):
    assert filecmp.cmp(
        A_ROOT / "contracts" / folder / f"{name}.json", FIXTURES / f"{name}.json", False
    )


def test_every_fixture_has_a_manifest():
    for rec in FIXTURES.glob("*.json"):
        if not rec.name.endswith(".manifest.json"):
            assert (FIXTURES / f"{rec.stem}.manifest.json").exists(), rec.name


def test_v2_is_a_valid_a_record_with_24_days():
    v1, v2 = load_raw("handbook_pdf"), load_raw("handbook_pdf_v2")
    a2 = load_a("handbook_pdf_v2")  # passes A's own validators, including the join rule
    assert (a2.document_version, a2.version_action, a2.previous_version) == ("v2", "revision", "v1")
    assert "20 days" in json.dumps(v1) and "24 days" in json.dumps(v2)
    assert "20 days" not in json.dumps(v2)
    assert a2.document_id == "DOC001" and a2.content_hash != v1["content_hash"]


# ---- acceptance and rejection --------------------------------------------------------


@pytest.mark.parametrize("name", ACCEPTED)
def test_a_fixture_passes_through(name):
    record, manifest = load_fixture(name)
    doc = from_component_a(record, manifest)
    assert doc.document_id == record.document_id
    assert doc.access_control == ["group:all-employees"]
    assert len(doc.pages) == len(record.pages)


def test_failed_sample_is_an_outcome_record_not_a_document():
    err = code_of(load_component_a, load_raw("failed")).error_code
    assert err is ErrorCode.B_UPSTREAM_INCOMPLETE


def test_partial_sample_is_refused_by_default():
    record, manifest = load_fixture("partial")
    err = code_of(from_component_a, record, manifest)
    assert err.error_code is ErrorCode.B_UPSTREAM_INCOMPLETE and err.retryable is False
    assert err.document_id == record.document_id


def test_partial_sample_is_accepted_with_the_flag():
    record, manifest = load_fixture("partial")
    doc = from_component_a(record, manifest, AdapterConfig(accept_partial=True))
    assert doc.processing_status == "partial" and doc.failed_pages == [2]
    assert [p.status for p in doc.pages] == ["ok", "failed", "ok"]
    assert [e.code.value for e in doc.errors] == ["OCR_FAILED"]


@pytest.mark.parametrize("status", ["failed", "rejected", "unknown"])
def test_other_processing_statuses_are_refused_even_with_accept_partial(status):
    record, manifest = load_fixture("handbook_pdf")
    bad = record.model_copy(update={"processing_status": status})  # skips A's validation
    err = code_of(from_component_a, bad, manifest, AdapterConfig(accept_partial=True))
    assert err.error_code is ErrorCode.B_UPSTREAM_INCOMPLETE


@pytest.mark.parametrize(
    "update",
    [
        {"security_status": "failed"},
        {"security_status": "unavailable"},
        {"redaction_status": "failed"},
    ],
)
def test_security_not_passed_is_refused(update):
    record, manifest = load_fixture("handbook_pdf")
    err = code_of(from_component_a, record.model_copy(update=update), manifest)
    assert err.error_code is ErrorCode.B_SECURITY_NOT_PASSED
    assert err.retryable is False


def test_incomplete_is_reported_before_security():
    record, manifest = load_fixture("handbook_pdf")
    bad = record.model_copy(update={"processing_status": "partial", "security_status": "failed"})
    assert code_of(from_component_a, bad, manifest).error_code is ErrorCode.B_UPSTREAM_INCOMPLETE


def test_schema_violation_is_input_invalid_and_does_not_leak_text():
    raw = load_raw("handbook_pdf")
    raw["pages"][0]["text"] = "SECRET-TEXT that no longer matches the blocks"
    err = code_of(load_component_a, json.dumps(raw)).error_code
    assert err is ErrorCode.B_INPUT_INVALID
    message = code_of(load_component_a, raw).message
    assert "SECRET-TEXT" not in message and "pages" in message


def test_manifest_for_another_document_or_tenant_is_refused():
    record, manifest = load_fixture("handbook_pdf")
    for update in ({"document_id": "OTHER"}, {"tenant_id": "other-tenant"}):
        err = code_of(from_component_a, record, manifest.model_copy(update=update))
        assert err.error_code is ErrorCode.B_INPUT_INVALID


def test_unknown_trust_level_is_quarantined():
    record, manifest = load_fixture("handbook_pdf")
    err = code_of(from_component_a, record, manifest.model_copy(update={"trust_level": "secret"}))
    assert err.error_code is ErrorCode.B_METADATA_INVALID
    assert err.resulting_state is DocumentState.QUARANTINED


# ---- offsets -------------------------------------------------------------------------


@pytest.mark.parametrize("name", ACCEPTED)
def test_every_block_offset_gives_back_the_exact_block_text(name):
    record, manifest = load_fixture(name)
    doc = from_component_a(record, manifest)
    for page, a_page in zip(doc.pages, record.pages, strict=True):
        assert page.text == a_page.text
        assert [b.block_id for b in page.blocks] == [b.block_id for b in a_page.blocks]
        for blk in page.blocks:
            assert page.text[blk.char_start : blk.char_end] == blk.text
            assert blk.char_end - blk.char_start == len(blk.text)
        for first, second in zip(page.blocks, page.blocks[1:], strict=False):
            assert second.char_start == first.char_end + 2  # the "\n\n" join


def test_offset_mismatch_is_input_invalid():
    record, manifest = load_fixture("handbook_pdf")
    page = record.pages[0]
    broken_block = page.blocks[1].model_copy(update={"text": "different text"})
    broken_page = page.model_copy(
        update={"blocks": [page.blocks[0], broken_block, *page.blocks[2:]]}
    )
    bad = record.model_copy(update={"pages": [broken_page, *record.pages[1:]]})
    err = code_of(from_component_a, bad, manifest)
    assert err.error_code is ErrorCode.B_INPUT_INVALID
    assert "p1-b2" in err.message


# ---- sections ------------------------------------------------------------------------


def test_sections_come_from_heading_blocks_only():
    record, manifest = load_fixture("handbook_pdf")
    doc = from_component_a(record, manifest)
    got = [
        (s.title, s.level, s.page_number, s.char_start, s.heading_path, s.locator.kind)
        for s in doc.sections
    ]
    assert got == [
        ("Employee Handbook", 1, 1, 0, ["Employee Handbook"], "page"),
        ("4 Employee Benefits", 2, 1, 60, ["Employee Handbook", "4 Employee Benefits"], "page"),
        (
            "4.2 Leave Policy",
            3,
            2,
            0,
            ["Employee Handbook", "4 Employee Benefits", "4.2 Leave Policy"],
            "page",
        ),
    ]
    headings = sum(b.type == "heading" for p in record.pages for b in p.blocks)
    assert len(doc.sections) == headings


@pytest.mark.parametrize("name", ["handbook_docx", "handbook_html", "pay_txt"])
def test_non_pdf_sections_have_a_locator_and_no_page_number(name):
    doc = from_component_a(*load_fixture(name))
    assert doc.sections
    for s in doc.sections:
        assert s.page_number is None
        assert s.locator.kind in ("paragraphs", "html_element", "lines")
        assert s.locator.ref or s.locator.start is not None
        assert doc.pages[s.page_index].text[s.char_start : s.char_start + len(s.title)] == s.title


# ---- locators ------------------------------------------------------------------------


@pytest.mark.parametrize("name", NON_PDF)
def test_non_pdf_blocks_have_a_locator_even_without_page_number(name):
    record, manifest = load_fixture(name)
    doc = from_component_a(record, manifest)
    for page, a_page in zip(doc.pages, record.pages, strict=True):
        assert page.page_number is None and page.locator is not None
        for blk, a_blk in zip(page.blocks, a_page.blocks, strict=True):
            assert blk.page_number is None
            loc = blk.locator
            expected = a_blk.location or a_page.location
            assert (loc.kind, loc.start, loc.end, loc.ref) == (
                expected.kind,
                expected.start,
                expected.end,
                expected.ref,
            )
            assert loc.page_label == a_page.page_label


def test_html_locator_is_the_element_ref():
    doc = from_component_a(*load_fixture("handbook_html"))
    refs = {b.locator.ref for p in doc.pages for b in p.blocks}
    assert "#benefits" in refs and all(r for r in refs)


@pytest.mark.parametrize("name", ["handbook_pdf", "scanned_pdf", "redacted", "table_25_rows"])
def test_pdf_blocks_carry_the_page_number_and_a_page_locator(name):
    doc = from_component_a(*load_fixture(name))
    for page in doc.pages:
        for blk in page.blocks:
            assert blk.page_number == page.page_number >= 1
            assert (blk.locator.kind, blk.locator.start) == ("page", page.page_number)
            assert blk.locator.page_label == str(page.page_number)


# ---- tables --------------------------------------------------------------------------


@pytest.mark.parametrize("name", ACCEPTED)
def test_table_blocks_are_skipped_for_text_and_every_table_is_present(name):
    record, manifest = load_fixture(name)
    doc = from_component_a(record, manifest)
    for page in doc.pages:
        for blk in page.blocks:
            assert blk.skip_for_text == (blk.type == "table")
    assert [t.table_id for t in doc.tables] == [t.table_id for t in record.tables]
    for t, a_t in zip(doc.tables, record.tables, strict=True):
        assert t.header_row == a_t.headers and t.rows == a_t.rows
        assert t.heading_path == a_t.heading_path and t.caption == a_t.caption
        assert t.page_number == a_t.page_number
        assert t.locator.kind == a_t.location.kind
    table_blocks = {b.table_id for p in doc.pages for b in p.blocks if b.type == "table"}
    assert table_blocks == {t.table_id for t in doc.tables}  # every table also has its block page


def test_table_page_index_points_at_the_page_with_its_block():
    doc = from_component_a(*load_fixture("handbook_docx"))
    (t,) = doc.tables
    assert any(b.table_id == t.table_id for b in doc.pages[t.page_index].blocks)


def test_caption_is_carried_when_a_provides_one():
    record = a_record([[H(1, "T"), TBL("t1", ["a", "b"], [["1", "2"]], caption="Table 1: Things")]])
    (t,) = from_component_a(record, default_manifest()).tables
    assert t.caption == "Table 1: Things" and t.header_row == ["a", "b"]


# ---- access control ------------------------------------------------------------------


def _record_with_groups(groups):
    ctx = {"visibility": "internal"} if groups is None else {"allowed_groups": groups}
    return a_record([[P("text")]], access_context=ctx)


def test_allowed_groups_become_group_principals_sorted_and_deduped():
    record = _record_with_groups(["hr", "all-employees", "hr", " eng "])
    doc = from_component_a(record, default_manifest())
    assert doc.access_control == ["group:all-employees", "group:eng", "group:hr"]


def test_already_prefixed_group_is_not_prefixed_twice():
    doc = from_component_a(_record_with_groups(["group:hr"]), default_manifest())
    assert doc.access_control == ["group:hr"]


def test_manifest_acl_is_an_intersection_never_a_widening():
    record = _record_with_groups(["all-employees", "hr"])
    narrowed = default_manifest(access_control=["group:hr", "group:finance"])
    assert from_component_a(record, narrowed).access_control == ["group:hr"]  # finance not added


def test_manifest_acl_absent_means_no_narrowing():
    record = _record_with_groups(["all-employees"])
    assert from_component_a(record, default_manifest(access_control=None)).access_control == [
        "group:all-employees"
    ]


@pytest.mark.parametrize(
    ("groups", "manifest_acl"),
    [
        (["all-employees"], []),  # manifest narrows to nobody
        (["all-employees"], ["group:finance"]),  # disjoint
        ([], None),
        (None, None),  # no allowed_groups key at all
        (["", "  "], None),
        ("all-employees", None),  # wrong type
        ([], ["group:hr"]),  # the manifest cannot add what A did not allow
    ],
)
def test_empty_acl_is_quarantined(groups, manifest_acl):
    err = code_of(
        from_component_a, _record_with_groups(groups), default_manifest(access_control=manifest_acl)
    )
    assert err.error_code is ErrorCode.B_ACL_MISSING
    assert err.resulting_state is DocumentState.QUARANTINED and err.retryable is False


def test_empty_acl_fixture_manifest_is_quarantined():
    record = load_a("handbook_pdf")
    err = code_of(from_component_a, record, load_manifest("handbook_pdf.empty_acl"))
    assert err.error_code is ErrorCode.B_ACL_MISSING


# ---- identity, labels, warnings --------------------------------------------------------


def test_identity_comes_from_a_and_labels_from_the_manifest():
    record, manifest = load_fixture("handbook_pdf")
    doc = from_component_a(record, manifest)
    for field in (
        "tenant_id",
        "document_id",
        "document_version",
        "content_hash",
        "title",
        "language",
        "source_type",
        "trace_id",
    ):
        assert getattr(doc, field) == getattr(record, field)
    assert doc.trace_id == record.trace_id and doc.source_type == "pdf"
    assert doc.provenance == record.provenance
    assert (doc.trust_level.value, doc.effective_date, doc.owner_department) == (
        "approved",
        manifest.effective_date,
        "HR",
    )
    assert doc.doc_type is None  # not in the manifest: M1 applies the folder rule


def test_a_warnings_pass_through_unchanged():
    warns = [
        PageWarning(code=WarningCode.LOW_OCR_CONFIDENCE, page_number=1, message="Low confidence"),
        PageWarning(code=WarningCode.EXTERNAL_LINK, page_number=None, message="Links out"),
    ]
    record = a_record([[P("text")]], warnings=warns)
    doc = from_component_a(record, default_manifest())
    assert doc.warnings == warns
    assert all(isinstance(w, PageWarning) for w in doc.warnings)


def test_b_has_no_normalized_document_of_its_own():
    import component_b.contracts as contracts
    from component_b.a_schema import NormalizedDocument

    assert not hasattr(contracts, "NormalizedDocument")
    assert NormalizedDocument.__module__ == "component_b.upstream.a_contract.output"
