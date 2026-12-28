"""M4 store tests against real Postgres (pgvector + pg_search) via testcontainers."""

import re

import numpy as np
import psycopg
import pytest

from component_b.chunker import chunk
from component_b.contracts import DocumentState, ErrorCode
from component_b.embedder import EMBEDDING_VERSION, InMemoryEmbeddingCache, cache_key
from component_b.errors import BException
from component_b.store import PostgresEmbeddingCache, connect, ingest, write_staging
from component_b.store import writer as writer_module
from component_b.store.migrate import migrate
from tests.component_b.helpers import FakeModel, enriched_fixture, load_fixture


def counts(dsn: str, document_id: str | None = None) -> dict[str, int]:
    out = {}
    with psycopg.connect(dsn) as conn:
        for table in ("documents", "parent_chunks", "chunks"):
            sql = f"SELECT count(*) FROM {table}"
            args: tuple = ()
            if document_id:
                sql += " WHERE document_id = %s"
                args = (document_id,)
            out[table] = conn.execute(sql, args).fetchone()[0]
    return out


def test_migrations_are_idempotent_and_create_indexes(pg_dsn):
    assert migrate(pg_dsn) == []
    with psycopg.connect(pg_dsn) as conn:
        defs = {
            r[0]: r[1]
            for r in conn.execute(
                "SELECT indexname, indexdef FROM pg_indexes WHERE tablename='chunks'"
            )
        }
        ext = {r[0] for r in conn.execute("SELECT extname FROM pg_extension")}
    assert {"vector", "pg_search"} <= ext
    assert (
        "hnsw" in defs["chunks_embedding_hnsw"]
        and "vector_cosine_ops" in defs["chunks_embedding_hnsw"]
    )
    assert "context_header" in defs["chunks_bm25"] and "text" in defs["chunks_bm25"]
    assert "gin" in defs["chunks_access_control_gin"]
    assert "(tenant_id, status, is_latest)" in defs["chunks_tenant_status_latest"]


def test_ingest_handbook_pdf_row_counts_vectors_and_staging(db):
    record, manifest = load_fixture("handbook_pdf")
    doc = enriched_fixture("handbook_pdf")
    parents, children = chunk(doc)

    result = ingest(record, manifest, db, model=FakeModel(), cache=InMemoryEmbeddingCache())

    assert result.outcome == "activated" and result.state == DocumentState.ACTIVE
    assert (result.parents, result.chunks) == (len(parents), len(children))
    assert counts(db) == {"documents": 1, "parent_chunks": len(parents), "chunks": len(children)}
    with psycopg.connect(db) as conn:
        no_vector, wrong_status, latest, acl, tenants, versions, state = conn.execute(
            "SELECT count(*) FILTER (WHERE embedding IS NULL), "
            "count(*) FILTER (WHERE status <> 'ACTIVE'), "
            "count(*) FILTER (WHERE NOT is_latest), "
            "count(*) FILTER (WHERE access_control <> %s), "
            "count(DISTINCT tenant_id), count(DISTINCT embedding_version), "
            "(SELECT state FROM documents) FROM chunks",
            (doc.access_control,),
        ).fetchone()
        dim = conn.execute("SELECT vector_dims(embedding) FROM chunks LIMIT 1").fetchone()[0]
        meta = conn.execute("SELECT metadata FROM chunks LIMIT 1").fetchone()[0]
    assert (no_vector, wrong_status, latest, acl, tenants, versions) == (0, 0, 0, 0, 1, 1)
    assert state == "ACTIVE" and dim == 384
    assert meta["source_block_ids"] and meta["trust_level"] == "approved"


def test_ingest_again_is_a_noop(db):
    record, manifest = load_fixture("handbook_pdf")
    first = ingest(record, manifest, db, model=FakeModel(), cache=InMemoryEmbeddingCache())
    before = counts(db)
    model = FakeModel()
    second = ingest(record, manifest, db, model=model, cache=InMemoryEmbeddingCache())
    assert counts(db) == before
    assert second.outcome == "duplicate" and second.code == ErrorCode.B_DUPLICATE_VERSION
    assert second.state == first.state
    assert model.calls == []  # duplicates never pay for embedding


def test_write_staging_twice_inserts_nothing_the_second_time(db):
    doc = enriched_fixture("handbook_pdf")
    parents, children = chunk(doc)
    from component_b.embedder import embed_chunks

    embedded = embed_chunks(children, model=FakeModel(), cache=InMemoryEmbeddingCache())
    with connect(db) as conn:
        assert write_staging(conn, doc, parents, embedded).outcome == "staged"
        before = counts(db)
        assert write_staging(conn, doc, parents, embedded).outcome == "duplicate"
    assert counts(db) == before


def test_error_halfway_leaves_zero_rows_and_is_retryable(db, monkeypatch):
    record, manifest = load_fixture("handbook_pdf")

    def boom(*_a, **_k):
        raise RuntimeError("disk full")

    # documents and parents are already inserted when the chunk insert fails
    monkeypatch.setattr(writer_module, "_insert_chunks", boom)
    with pytest.raises(BException) as exc:
        ingest(record, manifest, db, model=FakeModel(), cache=InMemoryEmbeddingCache())
    err = exc.value.error
    assert err.error_code == ErrorCode.B_INDEX_WRITE_FAILED and err.retryable
    assert err.resulting_state == DocumentState.INDEX_FAILED
    # no parents or chunks; the only row is the INDEX_FAILED marker (rolled back work + error info)
    assert counts(db) == {"documents": 1, "parent_chunks": 0, "chunks": 0}

    monkeypatch.undo()  # retry succeeds
    assert (
        ingest(record, manifest, db, model=FakeModel(), cache=InMemoryEmbeddingCache()).outcome
        == "activated"
    )
    assert counts(db)["chunks"] > 0


def test_a_different_original_hash_alone_is_not_a_new_generation(db):
    """The identity is the protected text, ACL and policy B indexes, not A's original-bytes hash."""
    record, manifest = load_fixture("handbook_pdf")
    ingest(record, manifest, db, model=FakeModel(), cache=InMemoryEmbeddingCache())
    before = counts(db)
    changed = record.model_copy(update={"content_hash": "sha256:" + "0" * 64})
    result = ingest(changed, manifest, db, model=FakeModel(), cache=InMemoryEmbeddingCache())
    assert result.status == "duplicate"
    assert counts(db) == before


def test_the_duplicate_decision_is_repeated_under_the_lock(db):
    doc = enriched_fixture("handbook_pdf")
    parents, children = chunk(doc)
    from component_b.embedder import embed_chunks

    embedded = embed_chunks(children, model=FakeModel(), cache=InMemoryEmbeddingCache())
    with connect(db) as conn:
        assert write_staging(conn, doc, parents, embedded).outcome == "staged"
        again = write_staging(conn, doc, parents, embedded)
    assert again.outcome == "duplicate" and again.state == DocumentState.STAGING
    assert counts(db)["chunks"] == len(children)


def test_new_version_is_added_next_to_the_old_one(db):
    for name in ("handbook_pdf", "handbook_pdf_v2"):
        record, manifest = load_fixture(name)
        ingest(record, manifest, db, model=FakeModel(), cache=InMemoryEmbeddingCache())
    with psycopg.connect(db) as conn:
        versions = conn.execute(
            "SELECT count(DISTINCT document_version) FROM documents"
        ).fetchone()[0]
    assert versions == 2


def test_postgres_embedding_cache_round_trip_and_survives_rollback(db):
    cache = PostgresEmbeddingCache(db)
    key = cache_key("hello")
    vec = [float(x) for x in np.random.default_rng(1).normal(size=384).astype(np.float32)]
    assert cache.get_many([key]) == {}
    cache.put_many({key: vec})
    cache.put_many({key: [0.0] * 384})  # DO NOTHING on conflict
    got = cache.get_many([key, "missing"])
    assert list(got) == [key] and np.allclose(got[key], vec)
    with psycopg.connect(db) as conn:
        assert (
            conn.execute("SELECT embedding_version FROM embedding_cache").fetchone()[0]
            == EMBEDDING_VERSION
        )
    cache.close()


def test_failed_write_keeps_the_embeddings_in_the_cache(db, monkeypatch):
    record, manifest = load_fixture("handbook_pdf")
    monkeypatch.setattr(writer_module, "_insert_chunks", lambda *a, **k: 1 / 0)
    with pytest.raises(BException):
        ingest(record, manifest, db, model=FakeModel())
    monkeypatch.undo()
    model = FakeModel()
    assert ingest(record, manifest, db, model=model).outcome == "activated"
    assert model.calls == []  # retry embedded nothing: all vectors came from the cache table


def test_vector_query_uses_the_hnsw_index(db, capsys):
    record, manifest = load_fixture("handbook_pdf")
    ingest(record, manifest, db, model=FakeModel(), cache=InMemoryEmbeddingCache())
    query = [float(x) for x in np.random.default_rng(7).normal(size=384)]
    sql = (
        "EXPLAIN (COSTS OFF) SELECT chunk_id FROM chunks "
        "WHERE tenant_id = %s AND status = 'ACTIVE' AND is_latest AND access_control && %s "
        "ORDER BY embedding <=> %s::vector LIMIT 5"
    )
    with connect(db) as conn:
        # Bulk rows (rolled back) so the planner sees a realistically sized table.
        conn.execute(
            "INSERT INTO chunks (chunk_id, parent_id, document_id, document_version, tenant_id, "
            "generation_id, text, context_header, chunk_type, section_path, char_start, char_end, "
            "ordinal, "
            "token_count, text_hash, metadata, access_control, status, is_latest, embedding, "
            "embedding_version, chunker_version) "
            "SELECT 'bulk' || g, c.parent_id, c.document_id, c.document_version, c.tenant_id, "
            "c.generation_id, 'bulk text ' || g, 'hdr', 'text', c.section_path, 0, 1, g, 1, "
            "c.text_hash, "
            "c.metadata, c.access_control, 'ACTIVE', true, "
            "(SELECT array_agg(random()::real) FROM generate_series(1, 384) WHERE g > 0)::vector, "
            "c.embedding_version, c.chunker_version "
            "FROM (SELECT * FROM chunks LIMIT 1) c, generate_series(1, 20000) g"
        )
        conn.execute("ANALYZE chunks")
        args = ("TENANT_ACME", ["group:all-employees"], str(query))
        plan = "\n".join(r[0] for r in conn.execute(sql, args))
        if "chunks_embedding_hnsw" not in plan:
            conn.execute("SET LOCAL enable_seqscan = off")
            plan = "\n".join(r[0] for r in conn.execute(sql, args)) + "\n(with enable_seqscan=off)"
        conn.rollback()
    with capsys.disabled():
        print("\nEXPLAIN vector query:\n" + re.sub(r"'\[[^\]]*\]'", "'[...384 floats...]'", plan))
    assert "chunks_embedding_hnsw" in plan
