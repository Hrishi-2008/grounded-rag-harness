"""Contract alignment tests for Component E integration specs (E-01 through E-05)."""

from __future__ import annotations

import hashlib
import types
from dataclasses import replace
from threading import Event
from time import time
from typing import Any
from unittest import TestCase
from unittest.mock import patch

from component_e.assessment import EvidenceMap, MappedAssessor, adapt_assessment
from component_e.b_registry import (
    RevisionLookupAdapter,
    RevisionRefSpec,
    lookup_chunk_to_source,
)
from component_e.budget import Ledger
from component_e.contracts import (
    Context,
    HarnessError,
    Identity,
    Request,
    Run,
    is_canonical_principal,
    require_canonical_principals,
)
from component_e.controller import Retrieval
from component_e.controls import Controls
from component_e.ingestion import Grant
from component_e.rails import DEFAULT_RAILS
from component_e.retrieval import ComponentC
from component_e.sources import resolve
from component_e.support_wire import (
    ASSESSMENT_SCHEMA_VERSION,
    SUPPORT_MAP_SCHEMA_VERSION,
    decode_assessment_envelope,
    decode_support_map,
)


def _sha256(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _valid_envelope(
    request_id: str = "r1",
    assessment_id: str = "a1",
    evidence_status: str = "sufficient",
    page_number: int | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": ASSESSMENT_SCHEMA_VERSION,
        "assessment_id": assessment_id,
        "package": {
            "request_id": request_id,
            "processing_status": "ok",
            "evidence_status": evidence_status,
            "error": None,
            "conflicts": [],
            "missing_information": [],
            "decision_details": {},
            "citations": [
                {
                    "chunk_id": "c1",
                    "document_id": "doc1",
                    "document_version": "v1",
                    "page_number": page_number,
                }
            ],
        },
    }


def _valid_support_map(
    request_id: str = "r1",
    attempt: int = 1,
    question: str = "How many days?",
    assessment_id: str = "a1",
    page_number: int | None = None,
    text: str = "Staff receive 12 days.",
) -> dict[str, Any]:
    return {
        "schema_version": SUPPORT_MAP_SCHEMA_VERSION,
        "request_id": request_id,
        "attempt": attempt,
        "question": question,
        "assessment_id": assessment_id,
        "authoritative": ["leave"],
        "complete": ["leave"],
        "requirements": [
            {
                "key": "leave",
                "status": "supported",
                "required_terms": ["12 days"],
                "depends_on": [],
                "synthesize": False,
                "high_risk": False,
                "citations": [
                    {
                        "chunk_id": "c1",
                        "document_id": "doc1",
                        "document_version": "v1",
                        "page_number": page_number,
                        "digest": hashlib.sha256(text.encode()).hexdigest(),
                        "start": 0,
                        "end": len(text),
                        "representation_id": "rep-1",
                        "binding": "bind-1",
                    }
                ],
            }
        ],
    }


def _b_chunk_and_origin(
    text: str = "Staff receive 12 days.",
    *,
    fmt: str = "txt",
    page: int | None = None,
    rendered_prefix: str = "",
) -> tuple[dict[str, Any], dict[str, Any]]:
    full = rendered_prefix + text
    segments: list[dict[str, Any]] = []
    pos = 0
    if rendered_prefix:
        segments.append(
            {
                "kind": "rendered",
                "role": "header",
                "chunk_start": 0,
                "chunk_end": len(rendered_prefix),
            }
        )
        pos = len(rendered_prefix)
    if fmt == "csv":
        loc = {"kind": "rows", "start": 1, "end": 1}
        segments.append(
            {
                "kind": "cell",
                "table_id": "t1",
                "page_index": 0,
                "page_number": None,
                "locator": loc,
                "row_index": 0,
                "column_index": 1,
                "column": "Leave",
                "chunk_start": pos,
                "chunk_end": len(full),
            }
        )
    else:
        loc_kind = "page" if fmt == "pdf" else "lines"
        loc = {"kind": loc_kind, "start": page if fmt == "pdf" else 1, "end": page if fmt == "pdf" else 1}
        segments.append(
            {
                "kind": "text",
                "block_id": "b1",
                "page_index": 0,
                "page_number": page,
                "locator": loc,
                "block_start": 0,
                "block_end": len(text),
                "chunk_start": pos,
                "chunk_end": len(full),
            }
        )
    chunk = {
        "chunk_id": "c1",
        "document_id": "doc1",
        "document_version": "v1",
        "generation_id": "gen-1",
        "tenant_id": "acme",
        "text": full,
        "page_start": page,
        "page_end": page,
        "metadata": {"access_control": ["group:hr"]},
    }
    origin = {
        "schema_version": "component-b.chunk-origin.v1",
        "offset_unit": "unicode_code_point",
        "chunk_id": "c1",
        "generation_id": "gen-1",
        "representation_id": "rep-1",
        "exact_digest": _sha256(full),
        "text_hash": _sha256(" ".join(full.split())),
        "source_block_ids": ["b1"],
        "segments": segments,
        "page_start": page,
        "page_end": page,
        "heading_path": ["Leave"],
    }
    return chunk, origin


class IntegrationContractTests(TestCase):
    def test_e01_canonical_principals(self) -> None:
        for ok in ("group:hr", "user:alice", "role:admin", "group:all employees"):
            self.assertTrue(is_canonical_principal(ok))
        for bad in ("hr", "staff", "group:", "group: lead", "admin:root", ""):
            self.assertFalse(is_canonical_principal(bad))
        self.assertEqual(
            require_canonical_principals(frozenset({"group:hr", "role:reader"})),
            frozenset({"group:hr", "role:reader"}),
        )
        with self.assertRaisesRegex(HarnessError, "INVALID_PRINCIPAL"):
            require_canonical_principals(frozenset({"staff"}))

    def test_e02_support_wire_strict_decoding(self) -> None:
        env = decode_assessment_envelope(_valid_envelope())
        self.assertEqual(env["assessment_id"], "a1")
        ctx = Context(
            Identity("u", "acme", frozenset({"group:hr"})),
            Request("k", "How many days?"),
            Run("r1", "t1", 5000),
        )
        evidence_map = EvidenceMap.from_wire(_valid_support_map())
        bound = evidence_map.bind(ctx, env)
        self.assertEqual(bound.status, "sufficient")

        # Duplicate entries in authoritative / required_terms / citations must fail.
        dup_auth = _valid_support_map()
        dup_auth["authoritative"] = ["leave", "leave"]
        with self.assertRaisesRegex(HarnessError, "INVALID_EVIDENCE_MAP"):
            decode_support_map(dup_auth)

        # Dependency cycle must fail.
        cyc = _valid_support_map()
        cyc["requirements"][0]["depends_on"] = ["leave"]
        with self.assertRaisesRegex(HarnessError, "INVALID_EVIDENCE_MAP"):
            decode_support_map(cyc)

        # Boolean page_number must fail.
        bool_page = _valid_envelope()
        bool_page["package"]["citations"][0]["page_number"] = True
        with self.assertRaisesRegex(HarnessError, "INVALID_ASSESSMENT"):
            decode_assessment_envelope(bool_page)

        # Unknown schema_version must fail.
        bad_ver = _valid_envelope()
        bad_ver["schema_version"] = "component-d.assessment.v99"
        with self.assertRaisesRegex(HarnessError, "INVALID_ASSESSMENT"):
            decode_assessment_envelope(bad_ver)

        # Inconsistent ok + error must fail.
        bad_err = _valid_envelope()
        bad_err["package"]["error"] = {"code": "boom"}
        with self.assertRaisesRegex(HarnessError, "INVALID_ASSESSMENT"):
            decode_assessment_envelope(bad_err)

        # Duplicate envelope citations must fail.
        dup_cit = _valid_envelope()
        dup_cit["package"]["citations"].append(dict(dup_cit["package"]["citations"][0]))
        with self.assertRaisesRegex(HarnessError, "ASSESSMENT_CITATIONS"):
            decode_assessment_envelope(dup_cit)

        # Missing required_terms on supported requirement must fail.
        no_terms = _valid_support_map()
        no_terms["requirements"][0]["required_terms"] = []
        with self.assertRaisesRegex(HarnessError, "INVALID_EVIDENCE_MAP"):
            decode_support_map(no_terms)

    def test_e05_conditional_sufficiency_fail_closed(self) -> None:
        env = _valid_envelope(evidence_status="conditionally_sufficient")
        env["package"]["missing_information"] = ["effective date"]
        ctx = Context(
            Identity("u", "acme", frozenset({"group:hr"})),
            Request("k", "How many days?"),
            Run("r1", "t1", 5000),
        )
        # Default stays fail-closed (insufficient).
        res = adapt_assessment(env, "r1")
        self.assertEqual(res.status, "insufficient")
        self.assertEqual(res.missing, ("effective date",))
        assessor = MappedAssessor(lambda *_: (env, None))
        self.assertEqual(assessor.assess(ctx, Retrieval("completed")).status, "insufficient")

    def test_e03_component_c_multiversion_and_canonical_check(self) -> None:
        item_v1 = types.SimpleNamespace(
            document_id="doc1", document_version="v1", chunk_id="shared"
        )
        item_v2 = types.SimpleNamespace(
            document_id="doc1", document_version="v2", chunk_id="shared"
        )
        fake_c = types.SimpleNamespace(
            Identity=lambda **kw: types.SimpleNamespace(**kw),
            Budget=lambda **kw: types.SimpleNamespace(**kw),
            Refinement=lambda **kw: types.SimpleNamespace(**kw),
            RetrievalRequest=lambda **kw: types.SimpleNamespace(**kw),
            retrieve=lambda req, kb: types.SimpleNamespace(
                query_id=req.request_id,
                original_query=req.query,
                status="completed",
                error=None,
                results=[item_v1, item_v2],
            ),
        )
        with patch("component_e.retrieval.import_module", return_value=fake_c):
            adapter = ComponentC(object(), canonical_principals=True)
            controls = Controls(Ledger(5000, lambda: 10), Event())
            # Bare principal rejected before dispatch.
            bad_ctx = Context(
                Identity("u", "acme", frozenset({"hr"})),
                Request("k", "policy"),
                Run("r1", "t1", 5000),
                controls,
            )
            with self.assertRaisesRegex(HarnessError, "INVALID_PRINCIPAL"):
                adapter.retrieve(bad_ctx)

            # Canonical principals + same chunk_id across distinct versions succeeds.
            good_ctx = Context(
                Identity("u", "acme", frozenset({"group:hr"})),
                Request("k", "policy"),
                Run("r1", "t1", 5000),
                controls,
            )
            hits = adapter.retrieve(good_ctx)
            self.assertEqual(hits.status, "completed")
            self.assertEqual(
                hits.reference_keys,
                (("doc1", "v1", "shared"), ("doc1", "v2", "shared")),
            )

            # True duplicate (document_id, document_version, chunk_id) is rejected.
            fake_c.retrieve = lambda req, kb: types.SimpleNamespace(
                query_id=req.request_id,
                original_query=req.query,
                status="completed",
                error=None,
                results=[item_v1, item_v1],
            )
            with self.assertRaisesRegex(HarnessError, "INVALID_REFERENCES"):
                adapter.retrieve(good_ctx)

    def test_e04_b_registry_lookup_and_origin_verification(self) -> None:
        identity = Identity("alice", "acme", frozenset({"group:hr"}))
        grant = Grant(
            frozenset({"group:hr"}),
            "public",
            "p1",
            "rep-1",
            time() + 3600,
            authorization_revision="auth-1",
            principal="alice",
        )

        # Non-PDF TXT with rendered header prefix excluded from approved_spans.
        chunk, origin = _b_chunk_and_origin(
            text="Staff receive 12 days.", fmt="txt", page=None, rendered_prefix="[Leave]\n"
        )
        src = lookup_chunk_to_source(
            chunk,
            origin,
            grant,
            identity,
            expected_document_id="doc1",
            expected_document_version="v1",
            expected_generation_id="gen-1",
        )
        self.assertIsNone(src.page)
        self.assertEqual(src.approved_spans, ((8, len(chunk["text"])),))
        self.assertEqual(src.source_type, "txt")
        self.assertEqual(resolve(identity, src.citation(), lambda *_: src, DEFAULT_RAILS).chunk, "c1")

        # PDF single-page preserves physical page number.
        pdf_chunk, pdf_origin = _b_chunk_and_origin(fmt="pdf", page=3)
        pdf_src = lookup_chunk_to_source(pdf_chunk, pdf_origin, grant, identity)
        self.assertEqual(pdf_src.page, 3)
        self.assertEqual(pdf_src.source_type, "pdf")

        # CSV cell segment maps 1-based cell ID.
        csv_chunk, csv_origin = _b_chunk_and_origin(text="12 days", fmt="csv", page=None)
        csv_src = lookup_chunk_to_source(csv_chunk, csv_origin, grant, identity)
        self.assertEqual(csv_src.cell, "t1:r1:c2")
        self.assertIsNone(csv_src.page)

        # Bad exact_digest fails closed with STALE_CHUNK.
        bad_origin = {**origin, "exact_digest": _sha256("tampered")}
        with self.assertRaisesRegex(HarnessError, "STALE_CHUNK"):
            lookup_chunk_to_source(chunk, bad_origin, grant, identity)

        # Tenant mismatch fails closed.
        other_tenant = {**chunk, "tenant_id": "other"}
        with self.assertRaisesRegex(HarnessError, "SOURCE_UNAVAILABLE"):
            lookup_chunk_to_source(other_tenant, origin, grant, identity)

        # Bare principal in chunk ACL fails closed.
        bare_acl = {**chunk, "metadata": {"access_control": ["hr"]}}
        with self.assertRaisesRegex(HarnessError, "INVALID_PRINCIPAL"):
            lookup_chunk_to_source(bare_acl, origin, grant, identity)

        # Segment gap fails closed with INVALID_OFFSET.
        gap_origin = {
            **origin,
            "segments": [origin["segments"][0], {**origin["segments"][1], "chunk_start": 9}],
        }
        with self.assertRaisesRegex(HarnessError, "INVALID_OFFSET"):
            lookup_chunk_to_source(chunk, gap_origin, grant, identity)

        # RevisionLookupAdapter checks request_id echo and schema_version.
        def fake_lookup(ctx: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, Any]:
            self.assertEqual(ctx["principals"], ["group:hr"])
            return {
                "schema_version": "component-b.lookup.v1",
                "request_id": ctx["request_id"],
                "items": [{"chunks": [{"chunk": chunk, "origin": origin}]}],
            }

        adapter = RevisionLookupAdapter(
            lookup_fn=fake_lookup,
            ref_for=lambda *_: RevisionRefSpec("doc1", "v1", "gen-1"),
            grant_for=lambda *_: grant,
            request_id_for=lambda: "req-1",
        )
        resolved = adapter(identity, "c1")
        assert resolved is not None
        self.assertEqual(resolved.chunk, "c1")

        mismatched = replace(
            adapter,
            lookup_fn=lambda ctx, items: {
                "schema_version": "component-b.lookup.v1",
                "request_id": "wrong",
                "items": [],
            },
        )
        with self.assertRaisesRegex(HarnessError, "SOURCE_UNAVAILABLE"):
            mismatched(identity, "c1")
