"""Contract tests using B's actual models. B is an optional integration dependency."""
import hashlib
import pytest

bc = pytest.importorskip("component_b.contracts")

from c_retrieval import Budget, ComponentBAdapter, Identity, RetrievalRequest, retrieve
from c_retrieval.kb import KBBackendError
from c_retrieval.models import AccessFilter


@pytest.fixture
def chunk():
    return bc.ChunkRecord(
        chunk_id="c1", parent_id="p1", document_id="doc1", document_version="v2",
        tenant_id="tenant", text="Paid leave is 20 days.", context_header="Leave",
        chunk_type="text", section_path=["Benefits", "Leave"], page_start=None,
        page_end=None, locator={"kind": "paragraphs", "start": 2, "end": 3},
        char_start=0, char_end=22, ordinal=0, token_count=5,
        text_hash="sha256:" + "a" * 64, chunker_version="v1",
        metadata={"doc_type": "policy", "title": "Leave", "trust_level": "approved",
                  "access_control": ["group:staff"], "acl_version": 1,
                  "trace_id": "trace-a", "source_block_ids": ["b2", "b3"]},
        generation_id="gen1", status="ACTIVE", is_latest=True, embedding_version="emb1",
    )


@pytest.fixture
def origin(chunk):
    return bc.ChunkOrigin(
        chunk_id=chunk.chunk_id, generation_id=chunk.generation_id,
        representation_id="rep1", exact_digest="sha256:" + hashlib.sha256(chunk.text.encode()).hexdigest(),
        text_hash=chunk.text_hash, source_block_ids=["b2", "b3"],
        segments=[
            {"kind": "text", "chunk_start": 0, "chunk_end": 4, "block_id": "b2",
             "page_index": 0, "locator": {"kind": "paragraphs", "start": 2, "end": 2},
             "block_start": 0, "block_end": 4},
            {"kind": "text", "chunk_start": 4, "chunk_end": 22, "block_id": "b3",
             "page_index": 0, "locator": {"kind": "paragraphs", "start": 3, "end": 3},
             "block_start": 5, "block_end": 23},
        ],
    )


class Facade:
    """In-memory transport with B's actual response and request types."""
    def __init__(self, chunk, origin):
        self.chunk, self.origin = chunk, origin
        self.calls = []
        self.mode = "ok"

    def _search(self, ctx, query, k, kind, filters):
        assert isinstance(ctx, bc.SearchContext)
        req = bc.SearchRequest(context=ctx, query_text=query, k=k, filters=filters)
        self.calls.append((kind, req))
        if self.mode == "raise":
            raise RuntimeError("backend unavailable")
        if self.mode == "malformed":
            return {"results": None}
        results = [] if self.mode in ("empty", "error") else [
            bc.SearchResult(rank=1, score=0.8 if kind == "vector" else 4.2, chunk=self.chunk)]
        return bc.SearchResponse(
            request_id=ctx.request_id, search_type=kind, index_version="index1",
            embedding_version="emb1", results=results, returned=len(results),
            took_ms=1, status="error" if self.mode == "error" else "ok")

    def keyword_search(self, ctx, query, k, filters):
        return self._search(ctx, query, k, "keyword", filters)

    def vector_search_text(self, ctx, query, k, filters):
        return self._search(ctx, query, k, "vector", filters)

    def get_chunks(self, ctx, ids):
        return [self.chunk] if self.chunk.chunk_id in ids else []

    def lookup_by_revision(self, ctx, refs):
        ref = refs[0]
        assert isinstance(ref, bc.RevisionRef)
        return bc.RevisionLookupResponse(
            request_id=ctx.request_id, index_version="index1", embedding_version="emb1",
            took_ms=1, items=[bc.LookupItem(
                document_id=ref.document_id, document_version=ref.document_version,
                generation_id=ref.generation_id,
                chunks=[bc.LookupChunk(chunk=self.chunk, origin=self.origin)])])

    def get_parent(self, ctx, child_id):
        return bc.ParentChunk(parent_id="p1", document_id="doc1", document_version="v2",
                              text="Parent text", section_path=["Benefits"])


@pytest.fixture
def facade(chunk, origin):
    return Facade(chunk, origin)


@pytest.fixture
def filt():
    return AccessFilter("tenant", frozenset({"group:staff"}), "req1", "trace1", 10000)


def test_real_contracts_context_request_and_scores(facade, filt):
    adapter = ComponentBAdapter(facade=facade)
    assert adapter.keyword_search("paid leave", filt, 5)[0].score == 4.2
    assert adapter.vector_search("paid leave", filt, 5)[0].score == 0.8
    for kind, req in facade.calls:
        assert isinstance(req, bc.SearchRequest)
        assert req.context.tenant_id == "tenant"
        assert req.context.principals == ["group:staff"]
        assert req.context.request_id == "req1"
        assert req.context.trace_id == "trace1"
        assert req.context.deadline_ms == 10000
        assert req.query_text == "paid leave" and req.k == 5


def test_origin_survives_retrieval_and_parent_reference(facade):
    adapter = ComponentBAdapter(facade=facade)
    request = RetrievalRequest("req1", "trace1", "paid leave",
                               Identity("alice", "tenant", frozenset({"group:staff"})),
                               Budget(10000, 5))
    result = retrieve(request, adapter)
    assert result.status == "completed" and len(result.results) == 1
    item = result.results[0]
    assert (item.document_id, item.document_version, item.chunk_id) == ("doc1", "v2", "c1")
    assert item.page_number is None and item.block_id is None
    assert item.parent_id == "p1" and item.section_path == ["Benefits", "Leave"]
    assert item.location["kind"] == "paragraphs"
    details = item.provenance["component_b"]
    assert details["source_block_ids"] == ["b2", "b3"]
    assert details["origin"]["segments"][1]["block_id"] == "b3"
    assert details["generation_id"] == "gen1" and details["representation_id"] == "rep1"
    assert details["exact_digest"] == facade.origin.exact_digest
    assert item.keyword_score == 4.2 and item.vector_score == 0.8
    assert item.metadata["trust_level"] == "approved"


@pytest.mark.parametrize("mode", ["raise", "error", "malformed"])
def test_errors_are_not_empty_results(facade, filt, mode):
    facade.mode = mode
    with pytest.raises(KBBackendError):
        ComponentBAdapter(facade=facade).keyword_search("leave", filt, 5)


def test_empty_response_is_not_an_error(facade, filt):
    facade.mode = "empty"
    assert ComponentBAdapter(facade=facade).keyword_search("leave", filt, 5) == []


def test_missing_origin_is_not_invented(facade, filt):
    facade.lookup_by_revision = lambda ctx, refs: bc.RevisionLookupResponse(
        request_id=ctx.request_id, index_version="index1", embedding_version="emb1",
        items=[], took_ms=1)
    item = ComponentBAdapter(facade=facade).get_chunks(["c1"], filt)["c1"]
    assert item.provenance["component_b"]["origin"] is None
    assert item.provenance["component_b"]["source_block_ids"] == ["b2", "b3"]


def test_mismatched_origin_is_rejected(facade, filt):
    facade.origin = facade.origin.model_copy(update={"exact_digest": "sha256:" + "0" * 64})
    with pytest.raises(KBBackendError):
        ComponentBAdapter(facade=facade).get_chunks(["c1"], filt)


def test_default_adapter_calls_real_facade_entry_points(monkeypatch, facade, filt):
    search = pytest.importorskip("component_b.facade.search")
    for name in ("keyword_search", "vector_search_text", "get_chunks",
                 "lookup_by_revision", "get_parent"):
        monkeypatch.setattr(search, name, getattr(facade, name))
    adapter = ComponentBAdapter()
    assert adapter.keyword_search("leave", filt, 5)[0].chunk_id == "c1"
    assert adapter.vector_search("leave", filt, 5)[0].score == 0.8
    chunks = adapter.get_chunks(["c1"], filt)
    assert adapter.visible_parent_ids(chunks, filt) == {"p1"}
    assert chunks["c1"].provenance["component_b"]["origin"]["representation_id"] == "rep1"
