"""Write the facade contract fixtures to contracts/fixtures/b_facade/v1/ from REAL facade calls.

Usage: python scripts/make_facade_fixtures.py   (from the repository root; needs the database of
`docker compose up -d --wait`, or B_DATABASE_URL pointing at a server where it may create one)

A throwaway database is created, three of A's fixtures are ingested with a deterministic fake
embedding model, every public call is made, and the database is dropped. Only `took_ms` is set
to 0 and floats are rounded, so the files change only when the facade's output changes.
"""

import json
import logging
import sys
import uuid
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.conninfo import make_conninfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from component_b import facade  # noqa: E402
from component_b.contracts import SearchContext  # noqa: E402
from component_b.embedder import InMemoryEmbeddingCache  # noqa: E402
from component_b.errors import BException  # noqa: E402
from component_b.store import ingest, migrate  # noqa: E402
from component_b.store.db import default_dsn  # noqa: E402
from tests.component_b.helpers import FakeModel, load_fixture  # noqa: E402

OUT_DIR = ROOT / "contracts" / "fixtures" / "b_facade" / "v1"
TENANT = "TENANT_ACME"
QUERY = "paid leave days per year"
# name -> allowed_groups: the TXT document is HR only, so there is something to be denied
CORPUS = {
    "handbook_pdf": ["all-employees"],
    "handbook_docx": ["all-employees"],
    "pay_txt": ["hr"],
}


@contextmanager
def _database(server_dsn: str):
    name = f"b_fixtures_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(server_dsn, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
    try:
        yield make_conninfo(server_dsn, dbname=name)
    finally:
        with psycopg.connect(server_dsn, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE "{name}" WITH (FORCE)')


def _ingest_corpus(dsn: str, model: FakeModel) -> dict[str, str]:
    """document_id -> generation_id"""
    generations = {}
    for name, groups in CORPUS.items():
        record, manifest = load_fixture(name)
        access = {**(record.access_context or {}), "allowed_groups": groups}
        record = record.model_copy(update={"access_context": access})
        result = ingest(record, manifest, dsn, model=model, cache=InMemoryEmbeddingCache())
        generations[result.document_id] = result.generation_id
    return generations


def _wire(value):
    """What goes over the wire: JSON-able, took_ms zeroed, floats rounded."""
    if hasattr(value, "model_dump"):
        return _wire(value.model_dump(mode="json"))
    if isinstance(value, dict):
        return {k: 0 if k == "took_ms" else _wire(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_wire(v) for v in value]
    return round(value, 4) if isinstance(value, float) else value


def _ctx(request_id: str, *, principals=("group:all-employees",), deadline_ms=10_000):
    return SearchContext(
        tenant_id=TENANT,
        principals=list(principals),
        request_id=request_id,
        deadline_ms=deadline_ms,
        trace_id=f"TRACE-{request_id}",
    )


def _ok(description, call, request, response, request_schema, response_schema) -> dict:
    return {
        "description": description,
        "call": f"facade.{call}",
        "schemas": {
            k: v for k, v in (("request", request_schema), ("response", response_schema)) if v
        },
        "request": _wire(request),
        "response": _wire(response),
    }


def _error(description, call, request, invoke) -> dict:
    try:
        invoke()
    except BException as exc:
        return {
            "description": description,
            "call": f"facade.{call}",
            "schemas": {"error": "BError"},
            "request": _wire(request),
            "error": _wire(exc.error),
        }
    raise AssertionError(f"{call} did not fail: {description}")


def _record_calls(dsn: str, model: FakeModel, generations: dict[str, str]) -> dict[str, dict]:
    out: dict[str, dict] = {}

    # --- search ---------------------------------------------------------------------------
    ctx = _ctx("REQ-KEYWORD")
    response = facade.keyword_search(ctx, QUERY, k=10)
    out["keyword_search"] = _ok(
        "BM25 search. Results are nested: results[].chunk is a ChunkRecord.",
        "keyword_search",
        {"context": ctx, "query_text": QUERY, "k": 10},
        response,
        "SearchRequest",
        "SearchResponse",
    )

    ctx = _ctx("REQ-VECTOR")
    version = facade.active_embedding_version()
    vector = [round(x, 6) for x in facade.embed_query(QUERY, model=model)]
    response = facade.vector_search(ctx, vector, k=30, embedding_version=version)
    out["vector_search"] = _ok(
        "Vector search: PDF chunks have pages; the DOCX chunk has page_start/page_end null and "
        "a locator; table chunks have char_start/char_end null. Scores come from a FAKE "
        "deterministic model: their values mean nothing.",
        "vector_search",
        {"context": ctx, "query_vector": vector, "embedding_version": version, "k": 30},
        response,
        "SearchRequest",
        "SearchResponse",
    )
    chunks = [r.chunk for r in response.results]
    pdf_text = next(c for c in chunks if c.document_id == "DOC001" and c.chunk_type == "text")
    table = next(c for c in chunks if c.chunk_type == "table")
    docx = next(c for c in chunks if c.document_id == "DOC002" and c.page_start is None)

    ctx = _ctx("REQ-TEXT")
    out["vector_search_text"] = _ok(
        "Vector search from text: embedded and searched under one reading of the active version.",
        "vector_search_text",
        {"context": ctx, "query_text": QUERY, "k": 5},
        facade.vector_search_text(ctx, QUERY, k=5, model=model),
        "SearchRequest",
        "SearchResponse",
    )

    embedded = facade.embed_query_versioned(QUERY, model=model)
    out["embed_query_versioned"] = _ok(
        "A query vector and its version, read once. The vector is from a FAKE model, cut to 4 "
        "of its 384 numbers here.",
        "embed_query_versioned",
        {"text": QUERY},
        {
            "vector": [round(x, 6) for x in embedded.vector[:4]],
            "embedding_version": embedded.embedding_version,
        },
        None,
        "QueryEmbedding",
    )

    ctx = _ctx("REQ-EMPTY")
    out["empty_result"] = _ok(
        "Nothing matches: status ok and an empty list, never an error.",
        "keyword_search",
        {"context": ctx, "query_text": "zzzz qqqq", "k": 10},
        facade.keyword_search(ctx, "zzzz qqqq", k=10),
        "SearchRequest",
        "SearchResponse",
    )

    # --- lookups --------------------------------------------------------------------------
    ids = [pdf_text.chunk_id, table.chunk_id, docx.chunk_id, "no-such-chunk"]
    ctx = _ctx("REQ-CHUNKS")
    out["get_chunks"] = _ok(
        "Hydration by id, in request order. The unknown id is simply absent.",
        "get_chunks",
        {"context": ctx, "chunk_ids": ids},
        facade.get_chunks(ctx, ids),
        "ChunkIdsRequest",
        ["ChunkRecord"],
    )
    ctx = _ctx("REQ-ORIGINS")
    out["get_origins"] = _ok(
        "Source maps of the same ids.",
        "get_origins",
        {"context": ctx, "chunk_ids": ids},
        facade.get_origins(ctx, ids),
        "ChunkIdsRequest",
        ["ChunkOrigin"],
    )
    ctx = _ctx("REQ-PARENT")
    out["get_parent"] = _ok(
        "The section around a chunk. null when the chunk is not visible.",
        "get_parent",
        {"context": ctx, "chunk_id": pdf_text.chunk_id},
        facade.get_parent(ctx, pdf_text.chunk_id),
        "ChunkRequest",
        "ParentChunk",
    )
    ctx = _ctx("REQ-NEIGHBORS")
    anchor = next(c for c in chunks if facade.get_neighbors(ctx, c.chunk_id, before=1, after=1))
    out["get_neighbors"] = _ok(
        "Chunks next to the anchor in the same section; the anchor is not included.",
        "get_neighbors",
        {"context": ctx, "chunk_id": anchor.chunk_id, "before": 1, "after": 1},
        facade.get_neighbors(ctx, anchor.chunk_id, before=1, after=1),
        "ChunkRequest",
        ["ChunkRecord"],
    )

    # --- registry lookup --------------------------------------------------------------------
    def ref(document_id, chunk_ids=None):
        return {
            "document_id": document_id,
            "document_version": "v1",
            "generation_id": generations[document_id],
            "chunk_ids": chunk_ids,
        }

    ctx = _ctx("REQ-LOOKUP")
    items = [ref("DOC001", [pdf_text.chunk_id, table.chunk_id]), ref("DOC003")]
    out["lookup_by_revision"] = _ok(
        "Two revisions asked, one readable: DOC003 is HR only and is absent without a trace.",
        "lookup_by_revision",
        {"context": ctx, "items": items},
        facade.lookup_by_revision(ctx, items),
        "LookupRequest",
        "RevisionLookupResponse",
    )
    ctx = _ctx("REQ-DENIED")
    items = [ref("DOC003")]
    out["lookup_by_revision_denied"] = _ok(
        "Nothing readable: the same answer as for a revision that does not exist.",
        "lookup_by_revision",
        {"context": ctx, "items": items},
        facade.lookup_by_revision(ctx, items),
        "LookupRequest",
        "RevisionLookupResponse",
    )

    # --- errors ------------------------------------------------------------------------------
    out["error_context_required"] = _error(
        "No SearchContext at all: no query runs, and there is no request_id to echo.",
        "keyword_search",
        {"context": None, "query_text": QUERY},
        lambda: facade.keyword_search(None, QUERY),
    )
    ctx = _ctx("REQ-BADFILTER")
    widen = {"access_control": ["group:hr"]}
    out["error_invalid_request"] = _error(
        "A filter that tries to touch permissions.",
        "keyword_search",
        {"context": ctx, "query_text": QUERY, "filters": widen},
        lambda: facade.keyword_search(ctx, QUERY, filters=widen),
    )
    bare = _ctx("REQ-PRINCIPAL", principals=("hr",))
    out["error_invalid_principals"] = _error(
        "An un-prefixed principal is refused, never turned into 'group:hr'.",
        "keyword_search",
        {"context": bare, "query_text": QUERY},
        lambda: facade.keyword_search(bare, QUERY),
    )
    ctx = _ctx("REQ-VERSION")
    short = vector[:4]
    out["error_embedding_version_mismatch"] = _error(
        "A query vector made with another model.",
        "vector_search",
        {"context": ctx, "query_vector": short, "embedding_version": "other-model@1"},
        lambda: facade.vector_search(ctx, short, embedding_version="other-model@1"),
    )
    slow = _ctx("REQ-TIMEOUT", deadline_ms=50)
    with psycopg.connect(dsn) as blocker:  # a real timeout: the table is locked
        blocker.execute("LOCK TABLE chunks IN ACCESS EXCLUSIVE MODE")
        out["error_timeout"] = _error(
            "deadline_ms passed. retryable is true.",
            "keyword_search",
            {"context": slow, "query_text": QUERY},
            lambda: facade.keyword_search(slow, QUERY),
        )
        blocker.rollback()
    ctx = _ctx("REQ-DOWN")
    facade.configure("postgresql://nobody@127.0.0.1:1/none")  # nothing listens there
    out["error_backend_unavailable"] = _error(
        "The database cannot be reached. retryable is true; no connection details.",
        "keyword_search",
        {"context": ctx, "query_text": QUERY},
        lambda: facade.keyword_search(ctx, QUERY),
    )
    return out


def build(server_dsn: str) -> dict[str, dict]:
    model = FakeModel()
    audit = logging.getLogger("component_b.audit")
    level = audit.level
    audit.setLevel(logging.CRITICAL)  # the unavailable-database call cannot be audited
    try:
        with _database(server_dsn) as dsn:
            migrate(dsn)
            facade.configure(dsn)
            try:
                return _record_calls(dsn, model, _ingest_corpus(dsn, model))
            finally:
                facade.configure(None)
    finally:
        audit.setLevel(level)


def render(fixture: dict) -> str:
    return json.dumps(fixture, indent=2, ensure_ascii=False) + "\n"


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, fixture in build(default_dsn()).items():
        (OUT_DIR / f"{name}.json").write_text(render(fixture), encoding="utf-8", newline="\n")
        print(f"wrote {name}.json")


if __name__ == "__main__":
    main()
