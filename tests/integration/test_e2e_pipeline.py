"""Cross-component end-to-end integration tests for A -> B -> C -> D -> E on integration/final-validation.

These tests use the real component implementations and contract validators across all five
components in one repository. External PostgreSQL/pgvector and LLM network calls are stubbed
only where the local environment has no Docker/Postgres or live model endpoint.
"""
from __future__ import annotations

import copy
import hashlib
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from c_retrieval import (
    Budget,
    ComponentBAdapter,
    Identity,
    MockKB,
    RetrievalRequest,
    load_chunks,
    retrieve,
)
from c_retrieval.kb import KBBackendError
from c_retrieval.models import Chunk, RankedChunk
from component_b.adapters import build_receipt, load_delivery, receipt_from_ingest
from component_b.contracts import (
    ChunkOrigin,
    ChunkRecord,
    DocumentState,
    ErrorCode as BErrorCode,
    IngestionManifest,
    LookupChunk,
    LookupItem,
    ParentChunk,
    RevisionLookupResponse,
    RevisionRef,
    SearchContext,
    SearchRequest,
    SearchResponse,
    SearchResult,
)
from component_d.adapters import from_component_c_dict
from component_d.contracts import EvidenceStatus, PermissionScope
from component_d.integration_contract import (
    SupportMapSidecar,
    build_support_map,
)
from component_d.pipeline import assess_with_support_map
from component_e.assessment import adapt_assessment, snapshot_attempt
from component_e.budget import Ledger
from component_e.contracts import (
    Context,
    Identity as EIdentity,
    Request as ERequest,
    Run as ERun,
)
from component_e.controls import Controls
from component_e.retrieval import ComponentC as EComponentC
from component_e.support_wire import decode_support_map

REPO_ROOT = Path(__file__).resolve().parents[2]
HANDOFF_DIR = REPO_ROOT / "component_a" / "contracts" / "handoff"
DELIVERY_NEW = HANDOFF_DIR / "delivery_new.json"
NOTICE_REJECTED = HANDOFF_DIR / "notice_rejected.json"
MOCK_KB_PATH = REPO_ROOT / "mocks" / "mock_kb.json"


def _make_b_chunk(
    chunk_id: str = "c1",
    doc_id: str = "DOC001",
    doc_ver: str = "v1",
    gen_id: str = "gen-1",
    text: str = "Paid leave is 20 days per year.",
    tenant_id: str = "acme",
    acl: list[str] | None = None,
) -> ChunkRecord:
    acl_list = acl if acl is not None else ["group:all-employees"]
    return ChunkRecord(
        chunk_id=chunk_id,
        parent_id="p1",
        document_id=doc_id,
        document_version=doc_ver,
        tenant_id=tenant_id,
        text=text,
        context_header="Employee Handbook > Leave Policy",
        chunk_type="text",
        section_path=["Employee Handbook", "Leave Policy"],
        page_start=2,
        page_end=2,
        locator={"kind": "page", "start": 2, "end": 2, "ref": None},
        char_start=0,
        char_end=len(text),
        ordinal=0,
        token_count=max(1, len(text.split())),
        text_hash="sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest(),
        chunker_version="v1",
        metadata={
            "doc_type": "policy",
            "title": "Employee Handbook 2026",
            "trust_level": "approved",
            "access_control": acl_list,
            "acl_version": 1,
            "trace_id": "TRACE-1",
            "source_block_ids": ["p2-b2"],
        },
        generation_id=gen_id,
        status=DocumentState.ACTIVE,
        is_latest=True,
        embedding_version="emb-v1",
    )


def _make_b_origin(chunk: ChunkRecord, rep_id: str) -> ChunkOrigin:
    digest = "sha256:" + hashlib.sha256(chunk.text.encode("utf-8")).hexdigest()
    return ChunkOrigin(
        chunk_id=chunk.chunk_id,
        generation_id=chunk.generation_id,
        representation_id=rep_id,
        exact_digest=digest,
        text_hash=chunk.text_hash,
        source_block_ids=["p2-b2"],
        segments=[
            {
                "kind": "text",
                "chunk_start": 0,
                "chunk_end": len(chunk.text),
                "block_id": "p2-b2",
                "page_index": 1,
                "page_number": 2,
                "locator": {"kind": "page", "start": 2, "end": 2, "ref": None},
                "block_start": 0,
                "block_end": len(chunk.text),
            }
        ],
        page_start=2,
        page_end=2,
        heading_path=list(chunk.section_path),
    )


class _InMemoryBFacade:
    """In-memory B facade using real component_b.contracts models."""

    def __init__(self, chunk: ChunkRecord, origin: ChunkOrigin):
        self.chunk = chunk
        self.origin = origin
        self.fetch_override = None
        self.fail_error = None

    def _search(self, ctx: SearchContext, query_text: str, k: int, kind: str) -> SearchResponse:
        if self.fail_error is not None:
            raise self.fail_error
        # Enforce tenant + canonical principal ACL before top_k
        allowed = (
            ctx.tenant_id == self.chunk.tenant_id
            and bool(set(ctx.principals) & set(self.chunk.metadata.access_control))
        )
        results = (
            [SearchResult(rank=1, score=0.9 if kind == "vector" else 3.5, chunk=self.chunk)]
            if allowed and query_text.strip()
            else []
        )
        return SearchResponse(
            request_id=ctx.request_id,
            search_type=kind,
            index_version="emb-v1|bm25-v1|gen:test",
            embedding_version="emb-v1",
            results=results[:k],
            returned=len(results[:k]),
            took_ms=1,
            status="ok",
        )

    def keyword_search(self, ctx, query_text, k=30, filters=None):
        return self._search(ctx, query_text, k, "keyword")

    def vector_search_text(self, ctx, query_text, k=30, filters=None, *, model=None):
        return self._search(ctx, query_text, k, "vector")

    def get_chunks(self, ctx, chunk_ids, *, include_superseded=False):
        if self.fetch_override is not None:
            return self.fetch_override(ctx, chunk_ids)
        if (
            ctx.tenant_id == self.chunk.tenant_id
            and self.chunk.chunk_id in chunk_ids
            and bool(set(ctx.principals) & set(self.chunk.metadata.access_control))
        ):
            return [self.chunk]
        return []

    def lookup_by_revision(self, ctx, refs, *, include_superseded=False):
        items = []
        for ref in refs:
            if (
                ref.document_id == self.chunk.document_id
                and ref.document_version == self.chunk.document_version
                and ref.generation_id == self.chunk.generation_id
            ):
                items.append(
                    LookupItem(
                        document_id=ref.document_id,
                        document_version=ref.document_version,
                        generation_id=ref.generation_id,
                        chunks=[LookupChunk(chunk=self.chunk, origin=self.origin)],
                    )
                )
        return RevisionLookupResponse(
            request_id=ctx.request_id,
            index_version="emb-v1|bm25-v1|gen:test",
            embedding_version="emb-v1",
            items=items,
            took_ms=1,
        )

    def get_parent(self, ctx, chunk_id, *, include_superseded=False):
        if chunk_id == self.chunk.chunk_id and ctx.tenant_id == self.chunk.tenant_id:
            return ParentChunk(
                parent_id=self.chunk.parent_id,
                document_id=self.chunk.document_id,
                document_version=self.chunk.document_version,
                text="Employee Handbook > Leave Policy full section",
                section_path=list(self.chunk.section_path),
            )
        return None


def _e_context(run_id: str, query: str, subjects: frozenset[str], attempt: int = 1) -> Context:
    ledger = Ledger(deadline_ms=5000, clock=lambda: 0)
    controls = Controls(ledger, threading.Event())
    return Context(
        run=ERun(run_id=run_id, trace_id="TRACE-1", deadline_ms=5000),
        request=ERequest(key=f"key-{run_id}", query=query),
        identity=EIdentity(user_id="alice", tenant_id="acme", subjects=subjects),
        attempt=attempt,
        controls=controls,
    )


def test_scenario_1_a_to_b_to_c_to_d_to_e_happy_path():
    # A -> B Delivery validation & Receipt
    delivery = json.loads(DELIVERY_NEW.read_text(encoding="utf-8"))
    loaded = load_delivery(delivery)
    rep_id = loaded.representation_id
    assert rep_id is not None
    receipt = receipt_from_ingest(
        rep_id,
        loaded.document.tenant_id,
        SimpleNamespace(status="activated", error=None, code=None),
    )
    assert receipt["status"] == "activated"

    # B -> C via real ComponentBAdapter + real B contract models
    b_chunk = _make_b_chunk()
    b_origin = _make_b_origin(b_chunk, rep_id)
    adapter = ComponentBAdapter(facade=_InMemoryBFacade(b_chunk, b_origin))

    # E -> C retrieval (attempt 1 maps to D snapshot attempt 0)
    e_c = EComponentC(adapter, max_chunks=5, canonical_principals=True)
    ctx = _e_context("run-1", "How many paid leave days per year?", frozenset({"group:all-employees"}), attempt=1)
    e_ret = e_c.retrieve(ctx)
    assert e_ret.status == "completed"
    assert len(e_ret.references) == 1
    assert snapshot_attempt(ctx.attempt) == 0

    # Verify C -> D provenance propagation
    c_dict = e_ret.upstream.to_dict()
    ev_input = from_component_c_dict(
        c_dict,
        permission_scope=PermissionScope(tenant_id="acme", subjects=frozenset({"group:all-employees"})),
        attempt=snapshot_attempt(ctx.attempt),
    )
    cand = ev_input.candidates[0]
    assert cand.generation_id == b_chunk.generation_id
    assert cand.representation_id == rep_id
    assert cand.exact_digest == b_origin.exact_digest
    assert cand.exact_digest != loaded.representation["protected_digest"]

    # D -> E assessment envelope + SupportMap sidecar
    env, sidecar = assess_with_support_map(
        ev_input,
        assessment_id="assess-1",
        support_attempt=ctx.attempt,
    )
    assert env.package.request_id == "run-1"
    if sidecar is not None:
        decoded = decode_support_map(sidecar.model_dump(mode="json"))
        assert decoded.attempt == 1


def test_scenario_2_empty_retrieval_and_notice_rejection():
    # IntakeNotice never enters ingestion
    notice = json.loads(NOTICE_REJECTED.read_text(encoding="utf-8"))
    with pytest.raises(Exception) as exc:
        load_delivery(notice)
    assert exc.value.error.error_code is BErrorCode.B_UPSTREAM_INCOMPLETE

    # Empty retrieval with no matching ACL
    b_chunk = _make_b_chunk(acl=["group:executives"])
    b_origin = _make_b_origin(b_chunk, "rep-" + "a" * 32)
    adapter = ComponentBAdapter(facade=_InMemoryBFacade(b_chunk, b_origin))
    e_c = EComponentC(adapter, max_chunks=5, canonical_principals=True)
    ctx = _e_context("run-2", "paid leave", frozenset({"group:all-employees"}))
    e_ret = e_c.retrieve(ctx)
    assert e_ret.status == "empty"


def test_scenario_3_missing_fetched_evidence():
    b_chunk = _make_b_chunk()
    b_origin = _make_b_origin(b_chunk, "rep-" + "b" * 32)
    facade = _InMemoryBFacade(b_chunk, b_origin)
    facade.fetch_override = lambda ctx, ids: []
    adapter = ComponentBAdapter(facade=facade)
    req = RetrievalRequest(
        "req-3",
        "TRACE-1",
        "paid leave",
        Identity("alice", "acme", frozenset({"group:all-employees"})),
        Budget(1500, 5),
    )
    res = retrieve(req, adapter)
    assert res.status == "empty"
    assert res.status_reason == "fetched_evidence_missing"
    assert "fetch_missing_all" in res.warnings


def test_scenario_4_permission_denial_cross_tenant_and_acl():
    b_chunk = _make_b_chunk(tenant_id="other-tenant", acl=["group:all-employees"])
    b_origin = _make_b_origin(b_chunk, "rep-" + "c" * 32)
    adapter = ComponentBAdapter(facade=_InMemoryBFacade(b_chunk, b_origin))
    req = RetrievalRequest(
        "req-4",
        "TRACE-1",
        "paid leave",
        Identity("alice", "acme", frozenset({"group:all-employees"})),
        Budget(1500, 5),
    )
    res = retrieve(req, adapter)
    assert res.status == "empty"
    assert res.results == []


def test_scenario_5_and_6_contradiction_and_insufficient_evidence():
    chunks = load_chunks(str(MOCK_KB_PATH))
    kb = MockKB(chunks)
    req = RetrievalRequest(
        "req-5",
        "TRACE-1",
        "What is the exact quantum teleportation reimbursement policy?",
        Identity("alice", "acme", frozenset({"staff"})),
        Budget(1500, 5),
    )
    c_res = retrieve(req, kb)
    ev_input = from_component_c_dict(
        c_res.to_dict(),
        permission_scope=PermissionScope(tenant_id="acme", subjects=frozenset({"staff"})),
        attempt=0,
    )
    env, sidecar = assess_with_support_map(
        ev_input,
        assessment_id="assess-5",
        support_attempt=1,
    )
    assert env.package.evidence_status != EvidenceStatus.SUFFICIENT or sidecar is not None
    if env.package.evidence_status != EvidenceStatus.SUFFICIENT:
        assert sidecar is None


def test_scenario_7_refinement_and_attempt_numbering():
    assert snapshot_attempt(1) == 0
    assert snapshot_attempt(2) == 1
    assert snapshot_attempt(3) == 2

    chunks = load_chunks(str(MOCK_KB_PATH))
    kb = MockKB(chunks)
    e_c = EComponentC(kb, max_chunks=5)
    ctx_retry = _e_context("run-7", "approval timeline reimbursement", frozenset({"staff"}), attempt=2)
    e_ret = e_c.retrieve(ctx_retry)
    assert e_ret.status in ("completed", "exhausted", "empty")


def test_base_harness_completes_real_d_to_e_handoff(tmp_path):
    from dataclasses import replace
    from datetime import date
    from time import time

    from component_d.stages.evidence_models import QueryAspect, SourceRecord, SupportJudgment
    from component_e.b_registry import lookup_chunk_to_source
    from component_e.contracts import Config, Outcome, Request
    from component_e.ingestion import Grant
    from component_e.store import Store
    from rag_base import BaseHarness, ComponentDAssessor

    chunk = _make_b_chunk().model_copy(update={"char_start": 120, "char_end": 151})
    origin = _make_b_origin(chunk, "rep-1")
    identity = EIdentity("alice", "acme", frozenset({"group:all-employees"}))
    grant = Grant(identity.subjects, "public", "policy-v1", "rep-1", time() + 3600)

    def lookup(user, chunk_id):
        if user != identity or chunk_id != chunk.chunk_id:
            return None
        return lookup_chunk_to_source(chunk, origin, grant, user)

    question = "How many paid leave days per year?"
    aspect = QueryAspect(id="leave", text=question, entities=("paid leave",))
    record = SourceRecord(document_id="DOC001", document_version="v1",
                          authority_level="approved", effective_from=date(2025, 1, 1))

    # A deliberately narrow fixture verifier. It only recognizes this exact
    # question and sentence; it is not a general semantic model.
    def verify(requirement, candidate):
        if requirement == aspect and candidate.text == "Paid leave is 20 days per year.":
            return SupportJudgment(status="supported", confidence=1, quote=candidate.text)
        return SupportJudgment(status="unknown", confidence=0)

    assessor = ComponentDAssessor(
        lookup=lookup, registry=lambda _: {("DOC001", "v1"): record},
        plan=lambda _: (aspect,), verifier=verify,
    )
    store = Store(Config(tmp_path / "base.sqlite3"), lookup=lookup)
    facade = _InMemoryBFacade(chunk, origin)
    harness = BaseHarness.from_facade(
        facade=facade, store=store, assessment=assessor,
        judge=lambda *_: "unknown",
        relevant=lambda q, _r, _texts, _claim: q == question,
    )
    request = Request("base-1", question)
    events = []
    run = harness.run(identity, request, sink=events.append)
    assert run.outcome is Outcome.VERIFIED, " | ".join(str(e.reason) for e in events)
    body = store.committed(identity, request, run.run_id)
    assert "Paid leave is 20 days per year." in body
    assert "DOC001" in body
    assert harness.run(identity, request).run_id == run.run_id

    unknown = replace(assessor, verifier=lambda *_: SupportJudgment(status="unknown", confidence=0))
    assert replace(harness, assessment=unknown).run(
        identity, Request("base-unknown", question)
    ).outcome is Outcome.ABSTAINED

    facade.fail_error = TimeoutError("fixture timeout")
    assert harness.run(identity, Request("base-timeout", question)).outcome is Outcome.FAILED
    facade.fail_error = None

    wrong_source = replace(assessor, lookup=lambda *_: None)
    with pytest.raises(ValueError, match="same source resolver"):
        BaseHarness.from_facade(
            facade=_InMemoryBFacade(chunk, origin), store=store, assessment=wrong_source,
            judge=harness.judge, relevant=harness.relevant,
        )


def test_real_a_delivery_through_b_chunking_and_c_d(monkeypatch):
    from component_b.chunker import chunk_with_origins
    from component_b.contracts import IngestionManifest
    from component_b.metadata import enrich
    import component_b.chunker.chunker as chunker

    # Keep this integration fixture offline. Production uses B's model tokenizer.
    monkeypatch.setattr(chunker, "count_tokens", lambda s: len(s.split()))

    loaded = load_delivery(DELIVERY_NEW.read_text(encoding="utf-8"))
    manifest = IngestionManifest(doc_type="policy", trust_level="approved")
    enriched = enrich(loaded.document, manifest, representation_id=loaded.representation_id)
    _, children, origins = chunk_with_origins(enriched)
    pair = next((c, o) for c, o in zip(children, origins, strict=True)
                if "Paid leave is 20 days per year." in c.text)
    child, origin = pair
    record = ChunkRecord(
        **child.model_dump(), generation_id=enriched.generation.generation_id,
        status=DocumentState.ACTIVE, is_latest=True,
        embedding_version=enriched.generation.embedding_version,
    )
    adapter = ComponentBAdapter(facade=_InMemoryBFacade(record, origin))
    req = RetrievalRequest(
        "real-chunk", "trace", "paid leave",
        Identity("alice", "acme", frozenset({"group:all-employees"})), Budget(1500, 5),
    )
    result = retrieve(req, adapter)
    assert result.status == "completed"
    evidence = from_component_c_dict(result.to_dict())
    assert len(evidence.candidates) == 1
    candidate = evidence.candidates[0]
    assert candidate.document_id == loaded.document.document_id
    assert candidate.representation_id == loaded.representation_id
    assert candidate.exact_digest == origin.exact_digest
    assert "p2-b2" in candidate.source_block_ids
    from component_d.pipeline import assess
    package = assess(evidence)
    assert package.processing_status.value == "ok"


def test_scenario_8_backend_failure_propagates_through_c_and_e():
    b_chunk = _make_b_chunk()
    b_origin = _make_b_origin(b_chunk, "rep-" + "d" * 32)
    facade = _InMemoryBFacade(b_chunk, b_origin)
    facade.fail_error = KBBackendError("db offline", code="B_BACKEND_UNAVAILABLE", retryable=True)
    adapter = ComponentBAdapter(facade=facade)
    e_c = EComponentC(adapter, max_chunks=5, canonical_principals=True)
    ctx = _e_context("run-8", "paid leave", frozenset({"group:all-employees"}))
    e_ret = e_c.retrieve(ctx)
    assert e_ret.status == "error"
    assert e_ret.retryable is True


def test_scenario_9_deadline_exhaustion_stops_safely():
    b_chunk = _make_b_chunk()
    b_origin = _make_b_origin(b_chunk, "rep-" + "e" * 32)
    adapter = ComponentBAdapter(facade=_InMemoryBFacade(b_chunk, b_origin))
    req = RetrievalRequest(
        "req-9",
        "TRACE-1",
        "paid leave",
        Identity("alice", "acme", frozenset({"group:all-employees"})),
        Budget(deadline_ms=1, max_chunks=5),
    )
    # Force an already-expired deadline
    req_zero = copy.deepcopy(req)
    object.__setattr__(req_zero.budget, "deadline_ms", 0)
    res = retrieve(req_zero, adapter)
    assert res.status == "error"


def test_scenario_10_document_replacement_version_mismatch_detected():
    c_v1 = _make_b_chunk(doc_ver="v1", gen_id="gen-1")
    c_v2 = _make_b_chunk(doc_ver="v2", gen_id="gen-2")
    origin_v1 = _make_b_origin(c_v1, "rep-" + "f" * 32)
    facade = _InMemoryBFacade(c_v1, origin_v1)
    # Simulate replacement happening between search (v1) and fetch (v2)
    facade.fetch_override = lambda ctx, ids: [c_v2]
    adapter = ComponentBAdapter(facade=facade)
    req = RetrievalRequest(
        "req-10",
        "TRACE-1",
        "paid leave",
        Identity("alice", "acme", frozenset({"group:all-employees"})),
        Budget(1500, 5),
    )
    res = retrieve(req, adapter)
    assert res.status == "empty"
    assert res.status_reason == "version_mismatch"
    assert "version_mismatch:c1" in res.warnings
    assert "fetch_missing_all" in res.warnings


def test_scenario_12_to_15_invalid_binding_digest_stale_rep_and_missing_provider(tmp_path):
    from datetime import date
    from time import time

    from component_d.stages.evidence_models import QueryAspect, SourceRecord, SupportJudgment
    from component_e.b_registry import lookup_chunk_to_source
    from component_e.contracts import Config, HarnessError, Request
    from component_e.ingestion import Grant
    from component_e.store import Store
    from rag_base import BaseHarness, ComponentDAssessor

    chunk = _make_b_chunk().model_copy(update={"char_start": 120, "char_end": 151})
    origin = _make_b_origin(chunk, "rep-1")
    identity = EIdentity("alice", "acme", frozenset({"group:all-employees"}))
    grant = Grant(identity.subjects, "public", "policy-v1", "rep-1", time() + 3600)
    question = "How many paid leave days per year?"
    aspect = QueryAspect(id="leave", text=question, entities=("paid leave",))
    record = SourceRecord(
        document_id="DOC001", document_version="v1", authority_level="approved", effective_from=date(2025, 1, 1)
    )

    def lookup_ok(user, chunk_id):
        return lookup_chunk_to_source(chunk, origin, grant, user) if user == identity and chunk_id == chunk.chunk_id else None

    def verify_ok(req, cand):
        return SupportJudgment(status="supported", confidence=1, quote=cand.text) if req == aspect else SupportJudgment(status="unknown", confidence=0)

    store = Store(Config(tmp_path / "sec.sqlite3"), lookup=lookup_ok)
    facade = _InMemoryBFacade(chunk, origin)

    # Scenario 15: missing/empty planner output fails closed (INVALID_REQUIREMENT / FAILED)
    empty_plan_assessor = ComponentDAssessor(
        lookup=lookup_ok, registry=lambda _: {("DOC001", "v1"): record}, plan=lambda _: (), verifier=verify_ok
    )
    h_empty_plan = BaseHarness.from_facade(
        facade=facade, store=store, assessment=empty_plan_assessor, judge=lambda *_: "unknown", relevant=lambda *_: True
    )
    assert h_empty_plan.run(identity, Request("s15", question)).outcome.value == "failed"

    # Scenario 13: tampered exact_digest in origin is rejected before reaching D
    bad_origin = origin.model_copy(update={"exact_digest": "sha256:" + "0" * 64})
    bad_facade = _InMemoryBFacade(chunk, bad_origin)
    adapter = ComponentBAdapter(facade=bad_facade)
    res_bad_digest = retrieve(
        RetrievalRequest("s13", "TRACE-1", "paid leave", Identity("alice", "acme", frozenset({"group:all-employees"})), Budget(1500, 5)),
        adapter,
    )
    assert res_bad_digest.status == "error"

    # Scenario 14: stale representation between D lookup and E store resolution fails closed
    stale_grant = Grant(identity.subjects, "public", "policy-v1", "rep-STALE", time() + 3600)
    stale_origin = origin.model_copy(update={"representation_id": "rep-STALE"})

    def lookup_stale(user, chunk_id):
        return lookup_chunk_to_source(chunk, stale_origin, stale_grant, user) if user == identity and chunk_id == chunk.chunk_id else None

    stale_store = Store(Config(tmp_path / "stale.sqlite3"), lookup=lookup_stale)
    stale_assessor = ComponentDAssessor(
        lookup=lookup_stale, registry=lambda _: {("DOC001", "v1"): record}, plan=lambda _: (aspect,), verifier=verify_ok
    )
    h_stale = BaseHarness.from_facade(
        facade=facade, store=stale_store, assessment=stale_assessor, judge=lambda *_: "unknown", relevant=lambda *_: True
    )
    assert h_stale.run(identity, Request("s14", question)).outcome.value != "verified"

    # Scenario 12: missing binding fails closed inside build_support_map (never publishes unbound citation)
    from component_d.contracts import CitationRef, EvidencePackage, EvidenceStatus, ProcessingStatus
    from component_d.integration_contract import AssessmentEnvelope, build_support_map
    env = AssessmentEnvelope(
        assessment_id="a12",
        package=EvidencePackage(
            request_id="r12",
            processing_status=ProcessingStatus.OK,
            evidence_status=EvidenceStatus.SUFFICIENT,
            citations=(
                CitationRef(
                    chunk_id="c1", document_id="DOC001", document_version="v1",
                    page_number=2, char_start=0, char_end=10, exact_digest="a" * 64, representation_id="rep-1",
                ),
            ),
            coverage_summary={
                "requirements": [{"id": "leave", "entities": ["paid leave"]}],
                "covered": ["leave"], "partial": [], "contradicted": [],
                "matrix": [{"requirement_id": "leave", "document_id": "DOC001", "document_version": "v1", "chunk_id": "c1", "status": "supported"}],
            },
            decision_details={
                "original_query": question,
                "context_trace": [{"citation": {"document_id": "DOC001", "document_version": "v1", "chunk_id": "c1"}, "source_offsets": [(0, 10)]}],
            },
        ),
    )
    with pytest.raises(ValueError, match="missing binding"):
        build_support_map(env, attempt=1, bindings={})
