"""Regression tests for Component C pre-merge fixes C-R01 through C-R06 and SC-03/SC-05."""
from __future__ import annotations

import hashlib
import time
import types
from types import SimpleNamespace

import pytest

from c_retrieval import Budget, ComponentBAdapter, Identity, RetrievalRequest, retrieve
from c_retrieval.contract import validate_result_dict
from c_retrieval.fusion import fuse
from c_retrieval.kb import KBBackendError
from c_retrieval.models import AccessFilter, Chunk, RankedChunk
from c_retrieval.security import permission_scope_hash


def _make_chunk(
    chunk_id: str = "c1",
    document_id: str = "doc1",
    document_version: str = "v2",
    generation_id: str = "gen1",
    parent_id: str | None = "p1",
    text: str = "Paid leave is 20 days.",
    tenant_id: str = "acme",
    acl: frozenset = frozenset({"group:staff"}),
) -> Chunk:
    digest = "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()
    return Chunk(
        chunk_id=chunk_id,
        document_id=document_id,
        document_version=document_version,
        text=text,
        page_number=2,
        parent_id=parent_id,
        section_path=("Benefits", "Leave"),
        tenant_id=tenant_id,
        access_control=acl,
        metadata={"doc_type": "policy", "access_control": sorted(acl)},
        provenance={"component_b": {"generation_id": generation_id}},
        block_id="b2",
        location={"kind": "page", "start": 2, "end": 2, "ref": None},
        generation_id=generation_id,
        representation_id="rep-" + "a" * 32,
        exact_digest=digest,
        text_hash=digest,
        page_start=2,
        page_end=2,
        char_start=0,
        char_end=len(text),
        source_block_ids=("b2",),
        segments=({"kind": "text", "chunk_start": 0, "chunk_end": len(text)},),
    )


def _req(deadline_ms: int = 1500, query: str = "paid leave") -> RetrievalRequest:
    return RetrievalRequest(
        request_id="req-1",
        trace_id="trace-1",
        query=query,
        identity=Identity("alice", "acme", frozenset({"group:staff"})),
        budget=Budget(deadline_ms=deadline_ms, max_chunks=10),
    )


class _StubKB:
    """Minimal SearchableKB stub supporting versioned RankedChunk and error control."""

    def __init__(self, kw_hits, vec_hits, chunks_map, *, parent_ids=None, kw_err=None, vec_err=None, fetch_err=None):
        self._kw_hits = kw_hits
        self._vec_hits = vec_hits
        self._chunks = chunks_map
        self._parents = parent_ids
        self._kw_err = kw_err
        self._vec_err = vec_err
        self._fetch_err = fetch_err
        self.fetch_called = False
        self.parent_called = False

    def keyword_search(self, query, filt, top_k):
        if self._kw_err:
            raise self._kw_err
        return list(self._kw_hits)

    def vector_search(self, query, filt, top_k):
        if self._vec_err:
            raise self._vec_err
        return list(self._vec_hits)

    def get_chunks(self, chunk_ids, filt):
        self.fetch_called = True
        if self._fetch_err:
            raise self._fetch_err
        return {cid: self._chunks[cid] for cid in chunk_ids if cid in self._chunks}

    def visible_parent_ids(self, chunks, filt):
        self.parent_called = True
        if self._parents is not None:
            return set(self._parents)
        return {c.parent_id for c in chunks.values() if c.parent_id}


def test_cr01_version_and_generation_mismatch_rejected():
    c_v2 = _make_chunk("c1", "doc1", "v2", "gen1")
    c_v3 = _make_chunk("c1", "doc1", "v3", "gen1")
    c_g2 = _make_chunk("c2", "doc2", "v1", "gen2")
    c_ok = _make_chunk("c3", "doc3", "v1", "gen1")

    kb_ok = _StubKB(
        [RankedChunk("c1", 1, 1.0, "doc1", "v2", "gen1")],
        [],
        {"c1": c_v2},
    )
    res_ok = retrieve(_req(), kb_ok)
    assert res_ok.status == "completed"
    assert len(res_ok.results) == 1
    assert validate_result_dict(res_ok.to_dict()) == []

    # Search V2 -> Fetch V3: rejected, never attaches V2 score to V3
    kb_ver = _StubKB(
        [RankedChunk("c1", 1, 1.0, "doc1", "v2", "gen1")],
        [],
        {"c1": c_v3},
    )
    res_ver = retrieve(_req(), kb_ver)
    assert res_ver.status == "empty"
    assert res_ver.status_reason == "version_mismatch"
    assert "version_mismatch:c1" in res_ver.warnings
    assert "fetch_missing_all" in res_ver.warnings

    # Mixed batch: mismatch dropped with warning, matching chunk kept
    kb_mix = _StubKB(
        [
            RankedChunk("c2", 1, 2.0, "doc2", "v1", "gen1"),
            RankedChunk("c3", 2, 1.0, "doc3", "v1", "gen1"),
        ],
        [],
        {"c2": c_g2, "c3": c_ok},
    )
    res_mix = retrieve(_req(), kb_mix)
    assert res_mix.status == "completed"
    assert [it.chunk_id for it in res_mix.results] == ["c3"]
    assert "version_mismatch:c2" in res_mix.warnings
    assert "fetch_partial:1" in res_mix.warnings

    # Conflicting kw vs vec identities caught during fusion
    with pytest.raises(KBBackendError) as exc_info:
        fuse(
            [RankedChunk("c1", 1, 1.0, "doc1", "v2", "gen1")],
            [RankedChunk("c1", 1, 0.9, "doc1", "v3", "gen1")],
            60,
            10,
        )
    assert exc_info.value.code == "version_mismatch"


def test_cr02_missing_fetched_evidence_distinct_from_empty_search():
    # Genuine empty search
    kb_empty = _StubKB([], [], {})
    res_empty = retrieve(_req(), kb_empty)
    assert res_empty.status == "empty"
    assert res_empty.status_reason is None
    assert "fetch_missing_all" not in res_empty.warnings

    # Search returned hit, fetch returned empty
    kb_gone = _StubKB([RankedChunk("c1", 1, 1.0, "doc1", "v1", "gen1")], [], {})
    res_gone = retrieve(_req(), kb_gone)
    assert res_gone.status == "empty"
    assert res_gone.status_reason == "fetched_evidence_missing"
    assert "fetch_missing_all" in res_gone.warnings

    # Partial fetch
    kb_partial = _StubKB(
        [RankedChunk("c1", 1, 1.0), RankedChunk("c2", 2, 0.5)],
        [],
        {"c1": _make_chunk("c1")},
    )
    res_partial = retrieve(_req(), kb_partial)
    assert res_partial.status == "completed"
    assert [it.chunk_id for it in res_partial.results] == ["c1"]
    assert "fetch_partial:1" in res_partial.warnings


def test_cr03_public_facade_detection_and_unsupported_rejection(monkeypatch):
    import c_retrieval.adapters.b_adapter as mod

    fake_contracts = types.SimpleNamespace(SearchContext=object)
    monkeypatch.setattr(mod.importlib, "import_module", lambda name: fake_contracts)

    # Public facade module/package recognized even without exporting SearchContext
    fake_pkg = types.ModuleType("component_b.facade")
    fake_pkg.keyword_search = lambda *a, **kw: None
    fake_pkg.vector_search_text = lambda *a, **kw: None
    fake_pkg.get_chunks = lambda *a, **kw: []
    adapter_pkg = ComponentBAdapter(fake_pkg)
    assert adapter_pkg._legacy is None
    assert adapter_pkg._facade is fake_pkg

    # Direct facade= injection validated
    with pytest.raises(TypeError):
        ComponentBAdapter(facade=object())

    # Legacy backend still works
    legacy = SimpleNamespace(
        keyword_search=lambda q, f, k: [],
        vector_search=lambda q, f, k: [],
        get_chunks=lambda ids, f: {},
    )
    assert ComponentBAdapter(legacy)._legacy is not None

    # Unsupported object rejected instead of silently falling back
    with pytest.raises(TypeError):
        ComponentBAdapter(object())
    with pytest.raises(TypeError):
        ComponentBAdapter(123)


def test_cr04_structured_backend_error_preserved():
    err = KBBackendError("invalid principal", code="B_INVALID_REQUEST", retryable=False)
    kb = _StubKB([], [], {}, kw_err=err, vec_err=err)
    res = retrieve(_req(), kb)
    assert res.status == "error"
    assert res.error is not None
    assert res.error.code == "B_INVALID_REQUEST"
    assert res.error.retryable is False
    assert "invalid principal" in res.error.message


def test_cr05_deadline_recalculated_and_blocks_post_expiry_calls(monkeypatch):
    import c_retrieval.adapters.b_adapter as mod

    seen_deadlines = []

    class FakeCtx:
        def __init__(self, **kw):
            seen_deadlines.append(kw["deadline_ms"])

    fake_contracts = types.SimpleNamespace(SearchContext=FakeCtx)
    monkeypatch.setattr(mod.importlib, "import_module", lambda name: fake_contracts)

    facade = SimpleNamespace(
        keyword_search=lambda *a, **kw: None,
        vector_search_text=lambda *a, **kw: None,
        get_chunks=lambda *a, **kw: [],
    )
    adapter = ComponentBAdapter(facade=facade)
    started = time.perf_counter()
    filt = AccessFilter("acme", frozenset({"group:staff"}), "req-1", "trace-1", 200, started)
    adapter._context(filt)
    time.sleep(0.03)
    adapter._context(filt)
    assert len(seen_deadlines) == 2
    assert seen_deadlines[1] < seen_deadlines[0]

    # Expired deadline stops before calling backend
    expired_filt = AccessFilter("acme", frozenset({"group:staff"}), "req-1", "trace-1", 10, started - 1.0)
    with pytest.raises(KBBackendError) as exc_info:
        adapter._context(expired_filt)
    assert exc_info.value.code == "backend_timeout"


def test_cr06_parent_lookup_deduplicates_siblings(monkeypatch):
    import c_retrieval.adapters.b_adapter as mod

    class FakeParent:
        @staticmethod
        def model_validate(v):
            return v

    fake_contracts = types.SimpleNamespace(
        SearchContext=lambda **kw: SimpleNamespace(**kw),
        ParentChunk=FakeParent,
    )
    monkeypatch.setattr(mod.importlib, "import_module", lambda name: fake_contracts)

    parent_calls = []

    def fake_get_parent(ctx, child_id):
        parent_calls.append(child_id)
        return SimpleNamespace(parent_id="p1", document_id="doc1", document_version="v2")

    facade = SimpleNamespace(
        keyword_search=lambda *a, **kw: None,
        vector_search_text=lambda *a, **kw: None,
        get_chunks=lambda *a, **kw: [],
        get_parent=fake_get_parent,
    )
    adapter = ComponentBAdapter(facade=facade)
    chunks = {
        "c1": _make_chunk("c1", "doc1", "v2", parent_id="p1"),
        "c2": _make_chunk("c2", "doc1", "v2", parent_id="p1"),
    }
    filt = AccessFilter("acme", frozenset({"group:staff"}), "req-1", "trace-1", 5000, time.perf_counter())
    visible = adapter.visible_parent_ids(chunks, filt)
    assert visible == {"p1"}
    assert len(parent_calls) == 1  # sibling deduplicated


def test_sc03_sc05_metadata_and_permission_scope_hash():
    c = _make_chunk("c1", "doc1", "v2", "gen1")
    kb = _StubKB([RankedChunk("c1", 1, 1.5, "doc1", "v2", "gen1")], [], {"c1": c})
    res = retrieve(_req(), kb)
    assert res.status == "completed"
    assert res.trace_id == "trace-1"
    assert res.attempt == 0
    assert res.schema_version == "component-c.retrieval.v1"
    assert res.permission_scope_hash is not None
    assert res.permission_scope_hash.startswith("sha256:")
    assert "group:staff" not in res.permission_scope_hash

    item = res.results[0]
    assert item.generation_id == "gen1"
    assert item.representation_id == c.representation_id
    assert item.exact_digest == c.exact_digest
    assert item.text_hash == c.text_hash
    assert item.page_start == 2 and item.page_end == 2
    assert item.char_start == 0 and item.char_end == len(c.text)
    assert item.source_block_ids == ["b2"]
    assert len(item.segments) == 1

    # Hash stability & tenant separation
    h1 = permission_scope_hash(AccessFilter("acme", frozenset({"group:a", "group:b"})))
    h2 = permission_scope_hash(AccessFilter("acme", frozenset({"group:b", "group:a"})))
    h3 = permission_scope_hash(AccessFilter("other", frozenset({"group:a", "group:b"})))
    assert h1 == h2 and h1 != h3
