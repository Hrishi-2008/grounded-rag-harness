"""Tests covering Component A v1.0 integration feedback:
1. Optional `page_number` (`None` for DOCX, TXT, CSV, HTML; `int >= 1` for PDF) +
   `block_id` and `location` passthrough without fabricating `page_number = 1`.
2. Exact group-name & tenant alignment between Component A's `access_context.allowed_groups`
   (mapped by B to `access_control`) and Platform `Identity.subjects`.
3. Version handling: default multi-version passthrough vs. opt-in `Config(latest_version_only=True)`.
"""
from __future__ import annotations

import json

from c_retrieval import (
    Budget,
    ComponentBAdapter,
    Config,
    Identity,
    MockKB,
    Refinement,
    RetrievalRequest,
    cli,
    load_chunks,
    retrieve,
)
from c_retrieval.contract import validate_result_dict


class _PydanticLikeLocation:
    """Simulates Component A's Pydantic v2 `Location` object when passed directly by B."""

    def __init__(self, kind: str, start: int | None, end: int | None, ref: str | None = None):
        self._data = {"kind": kind, "start": start, "end": end, "ref": ref}

    def model_dump(self) -> dict:
        return dict(self._data)


class _NonPdfBBackend:
    """Simulates Component B serving chunks derived from Component A v1.0 DOCX, CSV, TXT, HTML, and PDF."""

    def __init__(self):
        self.records = {
            "DOCX-1": {
                "chunk_id": "DOCX-1",
                "document_id": "DOC002",
                "document_version": "v1",
                "text": "Employee benefits handbook overview for all employees.",
                # Note: page_number omitted or None on DOCX in Component A v1.0
                "page_number": None,
                "block_id": "s1-b1",
                "location": _PydanticLikeLocation("paragraphs", 1, 2),
                "section_path": ["Employee Benefits"],
                "tenant_id": "TENANT_ACME",
                "access_control": ["all-employees"],
                "provenance": {"source_type": "docx", "source_id": "hr-portal"},
                "metadata": {"document_type": "handbook", "trust_level": "approved"},
            },
            "CSV-1": {
                "chunk_id": "CSV-1",
                "document_id": "DOC004",
                "document_version": "v1",
                "text": "Leave entitlement table rows for benefits.",
                # Intentionally omit `page_number` key altogether to test missing-page behavior
                "block_id": "t1-b1",
                "location": {"kind": "rows", "start": 2, "end": 4, "ref": None},
                "section_path": ["Leave Table"],
                "tenant_id": "TENANT_ACME",
                "access_control": ["all-employees"],
                "provenance": {"source_type": "csv", "source_id": "hr-portal"},
                "metadata": {"document_type": "table", "trust_level": "approved"},
            },
            "HTML-1": {
                "chunk_id": "HTML-1",
                "document_id": "DOC005",
                "document_version": "v1",
                "text": "Employee handbook HTML portal benefits summary.",
                "page_number": None,
                "block_id": "h1-b3",
                "location": {"kind": "html_element", "start": None, "end": None, "ref": "/html[1]/body[1]"},
                "section_path": ["Employee Handbook"],
                "tenant_id": "TENANT_ACME",
                "access_control": ["all-employees"],
                "provenance": {"source_type": "html", "source_id": "hr-portal"},
                "metadata": {"document_type": "portal", "trust_level": "approved"},
            },
            "TXT-1": {
                "chunk_id": "TXT-1",
                "document_id": "DOC006",
                "document_version": "v1",
                "text": "Payroll schedule plain text benefits notes.",
                "page_number": None,
                "block_id": "ln-1",
                "location": {"kind": "lines", "start": 10, "end": 18, "ref": None},
                "section_path": [],
                "tenant_id": "TENANT_ACME",
                "access_control": ["all-employees"],
                "provenance": {"source_type": "txt", "source_id": "hr-portal"},
                "metadata": {"document_type": "notes", "trust_level": "approved"},
            },
            "PDF-1": {
                "chunk_id": "PDF-1",
                "document_id": "DOC007",
                "document_version": "v1",
                "text": "Signed PDF benefits policy appendix.",
                "page_number": 4,
                "block_id": "p4-b2",
                "location": {"kind": "page", "start": 4, "end": 4, "ref": None},
                "section_path": ["Appendix"],
                "tenant_id": "TENANT_ACME",
                "access_control": ["all-employees"],
                "provenance": {"source_type": "pdf", "source_id": "hr-portal"},
                "metadata": {"document_type": "policy", "trust_level": "approved"},
            },
        }

    def _visible(self, flt: dict) -> list[dict]:
        return [
            r
            for r in self.records.values()
            if r["tenant_id"] == flt["tenant_id"] and (set(r["access_control"]) & set(flt["subjects"]))
        ]

    def keyword_search(self, query: str, flt: dict, top_k: int):
        vis = self._visible(flt)
        return [(r["chunk_id"], 5.0 - i * 0.5) for i, r in enumerate(vis[:top_k])]

    def vector_search(self, query: str, flt: dict, top_k: int):
        vis = self._visible(flt)
        return [(r["chunk_id"], 0.9 - i * 0.05) for i, r in enumerate(vis[:top_k])]

    def get_chunks(self, chunk_ids: list[str], flt: dict):
        allowed = {r["chunk_id"]: r for r in self._visible(flt)}
        return [allowed[cid] for cid in chunk_ids if cid in allowed]


def test_non_pdf_chunks_keep_page_number_none_and_pass_block_id_and_location():
    kb = ComponentBAdapter(_NonPdfBBackend())
    ident = Identity("emp-1", "TENANT_ACME", frozenset({"all-employees"}))
    res = retrieve(RetrievalRequest("req-a1", "tr-a1", "employee benefits", ident, Budget()), kb)

    assert res.status == "completed"
    payload = res.to_dict()
    assert validate_result_dict(payload) == []
    # Confirm full JSON serializability (even when B passed a Pydantic-like Location object)
    serialized = json.loads(json.dumps(payload))

    by_id = {item["chunk_id"]: item for item in serialized["results"]}
    assert set(by_id) == {"DOCX-1", "CSV-1", "HTML-1", "TXT-1", "PDF-1"}

    # Non-PDFs MUST have page_number = None (never fabricated as 1)
    for non_pdf_id, expected_kind in (
        ("DOCX-1", "paragraphs"),
        ("CSV-1", "rows"),
        ("HTML-1", "html_element"),
        ("TXT-1", "lines"),
    ):
        assert by_id[non_pdf_id]["page_number"] is None
        assert by_id[non_pdf_id]["block_id"] is not None
        assert by_id[non_pdf_id]["location"]["kind"] == expected_kind

    # PDF preserves real 1-based integer page_number
    assert by_id["PDF-1"]["page_number"] == 4
    assert by_id["PDF-1"]["block_id"] == "p4-b2"
    assert by_id["PDF-1"]["location"] == {"kind": "page", "start": 4, "end": 4, "ref": None}


def test_load_chunks_and_cli_support_null_page_number_without_error(tmp_path, monkeypatch, capsys):
    kb_file = tmp_path / "mock_kb.json"
    ids_file = tmp_path / "identities.json"
    kb_file.write_text(
        json.dumps(
            [
                {
                    "chunk_id": "DOCX-CLI",
                    "document_id": "DOC002",
                    "document_version": "v1",
                    "text": "Remote work equipment laptop policy in docx.",
                    "page_number": None,
                    "parent_id": None,
                    "section_path": ["Equipment"],
                    "tenant_id": "TENANT_ACME",
                    "access_control": ["all-employees"],
                    "block_id": "s2-b1",
                    "location": {"kind": "paragraphs", "start": 3, "end": 4, "ref": None},
                    "provenance": {"source_type": "docx"},
                    "metadata": {"document_type": "policy", "trust_level": "approved"},
                }
            ]
        ),
        encoding="utf-8",
    )
    ids_file.write_text(
        json.dumps({"alice": {"user_id": "alice", "tenant_id": "TENANT_ACME", "subjects": ["all-employees"]}}),
        encoding="utf-8",
    )

    loaded = load_chunks(str(kb_file))
    assert loaded[0].page_number is None and loaded[0].block_id == "s2-b1"

    monkeypatch.setattr(cli, "ROOT", str(tmp_path))
    cli.main(["--user", "alice", "--query", "remote work laptop"])
    table_out = capsys.readouterr().out
    assert "DOCX-CLI" in table_out and "-" in table_out


def test_contract_rejects_invalid_page_number_or_malformed_location(kb, make_request):
    valid = retrieve(make_request("annual leave days"), kb).to_dict()

    bad_page = dict(valid, results=[dict(valid["results"][0], page_number=0)])
    assert any("page_number" in p for p in validate_result_dict(bad_page))

    bad_html_loc = dict(
        valid,
        results=[dict(valid["results"][0], page_number=None, location={"kind": "html_element", "ref": ""})],
    )
    assert any("html_element" in p for p in validate_result_dict(bad_html_loc))

    bad_range_loc = dict(
        valid,
        results=[dict(valid["results"][0], page_number=None, location={"kind": "rows", "start": 5, "end": 2})],
    )
    assert any("rows" in p for p in validate_result_dict(bad_range_loc))


def test_group_and_tenant_vocabulary_must_match_between_a_groups_and_platform_subjects():
    kb = ComponentBAdapter(_NonPdfBBackend())

    # Mismatched subject vocabulary ("staff" vs Component A's "all-employees") fails closed
    mismatch_subj = Identity("emp-1", "TENANT_ACME", frozenset({"staff"}))
    res_denied = retrieve(RetrievalRequest("req-a2", "tr-a2", "employee benefits", mismatch_subj, Budget()), kb)
    assert res_denied.status == "empty" and res_denied.results == []

    # Mismatched tenant string ("acme" vs Component A's "TENANT_ACME") fails closed
    mismatch_tenant = Identity("emp-1", "acme", frozenset({"all-employees"}))
    res_wrong_tenant = retrieve(RetrievalRequest("req-a3", "tr-a3", "employee benefits", mismatch_tenant, Budget()), kb)
    assert res_wrong_tenant.status == "empty" and res_wrong_tenant.results == []


def test_version_filtering_default_vs_latest_version_only_toggle(kb, chunks, make_request):
    # 1. Default Config(latest_version_only=False) keeps both v2 and v1 when B returns both
    default_res = retrieve(make_request("annual leave calendar year", user="alice"), kb)
    default_ids = {r.chunk_id for r in default_res.results}
    assert {"L2-ANN", "L1-ANN"} <= default_ids

    # 2. Config(latest_version_only=True) filters out superseded / older document_version (`L1-ANN` v1)
    latest_cfg = Config(latest_version_only=True)
    latest_res = retrieve(make_request("annual leave calendar year", user="alice"), kb, latest_cfg)
    latest_ids = [r.chunk_id for r in latest_res.results]
    assert "L2-ANN" in latest_ids and "L1-ANN" not in latest_ids
    assert [r.fused_rank for r in latest_res.results] == list(range(1, len(latest_res.results) + 1))

    # 3. Refinement with latest_version_only=True does not surface superseded v1 when v2 was already seen
    seen_latest = frozenset(latest_ids)
    ref_res = retrieve(
        make_request("annual leave calendar year", user="alice", refinement=Refinement(1, (), seen_latest)),
        kb,
        latest_cfg,
    )
    assert ref_res.status == "exhausted" and ref_res.status_reason == "no_new_evidence"

    # 4. Numeric `v<int>` version ordering (`v10 > v2`, not lexicographic `"v10" < "v2"`)
    from dataclasses import replace
    v2 = next(c for c in chunks if c.chunk_id == "L2-ANN")
    v10 = replace(v2, chunk_id="L10-ANN", document_version="v10")
    multi_ver_kb = MockKB([v2, v10])
    v10_res = retrieve(make_request("annual leave calendar year", user="alice"), multi_ver_kb, latest_cfg)
    assert [r.chunk_id for r in v10_res.results] == ["L10-ANN"]
