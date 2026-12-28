"""Three rules, each tested against real Postgres:

1. ingestion writes the vector of the ACTIVE embedding version (and the pending one during a
   backfill), so a document ingested after a switch is searchable;
2. QUARANTINED / EMBED_FAILED / INDEX_FAILED are stored in `documents`, never searchable,
   counted by health() and listed by list_failed();
3. deleting the ACTIVE latest version promotes the previous SUPERSEDED one in the same transaction.
"""

import psycopg
import pytest
from pgvector.psycopg import register_vector

from component_b import facade
from component_b.contracts import DocumentState, ErrorCode, SearchContext
from component_b.embedder import EmbedderConfig, InMemoryEmbeddingCache
from component_b.errors import BException
from component_b.facade.active import load_active, reset_cache
from component_b.lifecycle import activate, delete, list_failed, record_failure
from component_b.store import connect, ingest, write_staging
from component_b.store import writer as writer_module
from scripts import reembed
from tests.component_b.helpers import FakeModel, enriched_fixture, load_a, load_fixture

S = DocumentState
TENANT = "TENANT_ACME"
NEXT_MODEL, NEXT_REV = "test/next-model", "rev1"
NEXT_DIM = 768


def ctx(tenant=TENANT, principals=None):
    return SearchContext(
        tenant_id=tenant,
        principals=principals or ["group:all-employees"],
        request_id="r1",
        deadline_ms=10_000,
    )


def put(dsn, name="handbook_pdf", *, manifest_update=None, model=None, next_model=None, **kw):
    record, manifest = load_fixture(name)
    if manifest_update:
        manifest = manifest.model_copy(update=manifest_update)
    return ingest(
        record,
        manifest,
        dsn,
        model=model or FakeModel(),
        next_model=next_model,
        cache=InMemoryEmbeddingCache(),
        **kw,
    )


def rows(dsn, sql, *args):
    with psycopg.connect(dsn) as conn:
        return conn.execute(sql, args).fetchall()


def searchable(dsn) -> int:
    """Chunks a search could return: the ones the facade permission SQL lets through."""
    return rows(dsn, "SELECT count(*) FROM chunks WHERE status = 'ACTIVE' AND is_latest")[0][0]


def any_hit(dsn, vector=None) -> bool:
    facade.configure(dsn)
    try:
        if vector is None:
            return bool(
                facade.keyword_search(ctx(), "leave policy employee manager request").results
            )
        return bool(facade.vector_search(ctx(), vector, k=5).results)
    finally:
        facade.configure(None)


@pytest.fixture
def facade_on(db):
    facade.configure(db)
    yield db
    facade.configure(None)


# --- 1. re-embedding: ingestion writes the active (and pending) version ----------------------


def test_ingest_after_switching_the_active_version_is_found_by_vector_search(facade_on):
    db = facade_on
    active = reembed.next_active(NEXT_MODEL, NEXT_REV)
    reembed.build_next_index(db)
    reembed.set_active(db, active)
    reset_cache()

    result = put(db, "handbook_pdf", next_model=FakeModel(dim=NEXT_DIM))
    assert result.state == S.ACTIVE

    # only the active vector is written: the built-in column stays empty
    n, with_next, with_old = rows(
        db,
        "SELECT count(*), count(embedding_next) FILTER (WHERE embedding_next_version = %s), "
        "count(embedding) FROM chunks",
        active.version,
    )[0]
    assert n > 0 and with_next == n and with_old == 0

    # query with the stored vector of one chunk: that chunk must come back first
    with psycopg.connect(db) as conn:
        register_vector(conn)
        chunk_id, vec = conn.execute(
            "SELECT chunk_id, embedding_next FROM chunks ORDER BY chunk_id LIMIT 1"
        ).fetchone()
    response = facade.vector_search(ctx(), vec.to_list(), k=5, embedding_version=active.version)
    assert response.embedding_version == active.version
    assert response.results[0].chunk.chunk_id == chunk_id


def test_pending_version_is_written_too_while_a_backfill_runs(db):
    pending = reembed.next_active(NEXT_MODEL, NEXT_REV)
    reembed.set_pending(db, pending)

    put(db, "handbook_pdf", next_model=FakeModel(dim=NEXT_DIM))

    n, both = rows(
        db,
        "SELECT count(*), count(*) FILTER (WHERE embedding IS NOT NULL AND "
        "embedding_next IS NOT NULL AND embedding_next_version = %s) FROM chunks",
        pending.version,
    )[0]
    assert n > 0 and both == n
    assert any_hit(db)  # the active (built-in) version still serves it

    reembed.set_pending(db, None)
    put(db, "pay_txt", next_model=FakeModel(dim=NEXT_DIM))
    (only_old,) = rows(
        db, "SELECT count(*) FROM chunks WHERE document_id = 'DOC003' AND embedding_next IS NULL"
    )[0]
    assert only_old > 0  # no pending version any more: only the active column is written


def test_activate_refuses_a_version_without_a_vector_for_the_active_embedding(db):
    """The flip happened between embedding and activation: the version must not go live."""
    doc = enriched_fixture("handbook_pdf")
    from component_b.chunker import chunk
    from component_b.embedder import embed_chunks

    parents, children = chunk(doc)
    embedded = embed_chunks(children, model=FakeModel(), cache=InMemoryEmbeddingCache())
    with connect(db) as conn:
        write_staging(conn, doc, parents, embedded)  # built-in column only
    reembed.set_active(db, reembed.next_active(NEXT_MODEL, NEXT_REV))
    reset_cache()
    with connect(db) as conn:
        with pytest.raises(BException) as exc:
            activate(conn, doc.document_id, doc.document_version)
        assert load_active(conn, fresh=True).column == "embedding_next"
    assert exc.value.error_code == ErrorCode.B_INDEX_WRITE_FAILED
    assert exc.value.error.retryable
    assert rows(db, "SELECT state FROM documents") == [("INDEX_FAILED",)]
    assert searchable(db) == 0


def test_rollback_refuses_when_chunks_have_no_builtin_vector(db):
    reembed.set_active(db, reembed.next_active(NEXT_MODEL, NEXT_REV))
    reset_cache()
    put(db, "handbook_pdf", next_model=FakeModel(dim=NEXT_DIM))
    with pytest.raises(SystemExit):
        reembed.rollback(db)
    reembed.rollback(db, force=True)
    assert rows(db, "SELECT count(*) FROM index_config WHERE key = 'active_embedding'")[0][0] == 0


# --- 2. failure states are stored ------------------------------------------------------------


def failed_row(dsn):
    (row,) = rows(
        dsn,
        "SELECT state, is_latest, error_code, error_message, error_stage, error_retryable, "
        "failed_at, tenant_id FROM documents",
    )
    return row


def nothing_searchable(dsn):
    assert searchable(dsn) == 0
    assert not any_hit(dsn)
    assert not any_hit(dsn, FakeModel().encode(["leave policy"])[0].tolist())
    assert (
        rows(dsn, "SELECT count(*) FROM chunks WHERE status IN ('ACTIVE', 'SUPERSEDED')")[0][0] == 0
    )


def test_quarantined_is_stored_with_error_and_never_searchable(db):
    with pytest.raises(BException) as exc:
        put(db, "handbook_pdf", manifest_update={"access_control": ["group:nobody"]})
    assert exc.value.error_code == ErrorCode.B_ACL_MISSING

    state, latest, code, message, stage, retryable, failed_at, tenant = failed_row(db)
    assert state == "QUARANTINED" and latest is False
    assert code == "B_ACL_MISSING" and message and failed_at is not None
    assert tenant == TENANT and retryable is False and stage
    nothing_searchable(db)


def test_embed_failed_is_stored_and_a_retry_replaces_it(db):
    with pytest.raises(BException) as exc:
        put(
            db,
            model=FakeModel(fail_times=99),
            embedder_config=EmbedderConfig(max_attempts=2, backoff_seconds=0),
        )
    assert exc.value.error_code == ErrorCode.B_EMBED_FAILED

    state, latest, code, message, _stage, retryable, failed_at, _t = failed_row(db)
    assert state == "EMBED_FAILED" and code == "B_EMBED_FAILED" and retryable is True
    assert failed_at is not None and "boom" not in message  # exception text is not stored
    nothing_searchable(db)
    assert rows(db, "SELECT count(*) FROM chunks")[0][0] == 0

    assert put(db).outcome == "activated"  # retry of the same version replaces the failed row
    (state, code) = rows(db, "SELECT state, error_code FROM documents")[0]
    assert state == "ACTIVE" and code is None
    assert searchable(db) > 0


def test_index_failed_on_write_stores_no_document_text(db, monkeypatch):
    secret = "SECRET-CLAUSE-TEXT"

    def boom(*_a, **_k):
        raise RuntimeError(secret)

    monkeypatch.setattr(writer_module, "_insert_chunks", boom)
    with pytest.raises(BException) as exc:
        put(db)
    assert exc.value.error_code == ErrorCode.B_INDEX_WRITE_FAILED

    state, _latest, code, message, _s, retryable, failed_at, _t = failed_row(db)
    assert state == "INDEX_FAILED" and code == "B_INDEX_WRITE_FAILED" and retryable is True
    assert failed_at is not None and secret not in message and "RuntimeError" in message
    nothing_searchable(db)

    monkeypatch.undo()
    assert put(db).outcome == "activated"


def test_index_failed_on_activation_check_is_stored(db):
    doc = enriched_fixture("handbook_pdf")
    from component_b.chunker import chunk
    from component_b.embedder import embed_chunks

    parents, children = chunk(doc)
    with connect(db) as conn:
        write_staging(
            conn,
            doc,
            parents,
            embed_chunks(children, model=FakeModel(), cache=InMemoryEmbeddingCache()),
        )
        conn.execute("DELETE FROM chunks WHERE chunk_id = %s", (children[0].chunk_id,))
        conn.commit()
        with pytest.raises(BException):
            activate(conn, doc.document_id, doc.document_version)

    state, latest, code, _m, _s, retryable, failed_at, _t = failed_row(db)
    assert (state, latest, code, retryable) == ("INDEX_FAILED", False, "B_INDEX_WRITE_FAILED", True)
    assert failed_at is not None
    assert rows(db, "SELECT DISTINCT status FROM chunks") == [("INDEX_FAILED",)]
    nothing_searchable(db)


def test_a_failure_record_never_overwrites_a_live_generation(db):
    from component_b.contracts import BError

    put(db, "handbook_pdf")
    live = enriched_fixture("handbook_pdf").generation
    error = BError(
        error_code=ErrorCode.B_EMBED_FAILED, message="x", retryable=True, stage="M3_embed",
        resulting_state=S.EMBED_FAILED,
    )  # fmt: skip
    common = dict(
        from_state=S.CHUNKED, tenant_id=TENANT, document_id="DOC001", document_version="v1",
        content_hash="sha256:" + "0" * 64,
    )  # fmt: skip
    with connect(db) as conn:
        # the live generation itself is never overwritten
        assert record_failure(conn, error, generation=live, **common) is False
        # a failed attempt at ANOTHER generation is stored next to it; the live one keeps serving
        assert record_failure(conn, error, **common) is True
    assert sorted(rows(db, "SELECT state, error_code FROM documents")) == [
        ("ACTIVE", None),
        ("EMBED_FAILED", "B_EMBED_FAILED"),
    ]
    assert searchable(db) > 0


def test_health_counts_documents_by_state_and_list_failed_is_tenant_scoped(facade_on):
    db = facade_on
    put(db, "handbook_pdf")
    with pytest.raises(BException):
        put(db, "pay_txt", manifest_update={"access_control": ["group:nobody"]})
    with pytest.raises(BException):
        put(
            db,
            "handbook_html",
            model=FakeModel(fail_times=99),
            embedder_config=EmbedderConfig(max_attempts=1, backoff_seconds=0),
        )

    health = facade.health()
    assert health.status == "ok"
    assert health.documents_by_state == {"ACTIVE": 1, "QUARANTINED": 1, "EMBED_FAILED": 1}

    with connect(db) as conn:
        failed = list_failed(conn, TENANT)
        assert {(f.document_id, f.state) for f in failed} == {
            ("DOC003", S.QUARANTINED),
            (load_a("handbook_html").document_id, S.EMBED_FAILED),
        }
        assert all(f.error_code and f.failed_at for f in failed)
        assert failed == sorted(failed, key=lambda f: f.failed_at, reverse=True)
        assert list_failed(conn, "OTHER_TENANT") == []
        with pytest.raises(BException):
            list_failed(conn, "")


# --- 3. deleting the latest version -------------------------------------------------------


def test_delete_v2_makes_v1_active_and_searchable_again(db):
    put(db, "handbook_pdf")
    put(db, "handbook_pdf_v2")
    assert [
        r[0]
        for r in rows(db, "SELECT DISTINCT document_version FROM chunks WHERE status = 'ACTIVE'")
    ] == ["v2"]

    with connect(db) as conn:
        result = delete(conn, "DOC001", "v2")
    assert result == ["v2"] and result.promoted == "v1"

    assert rows(db, "SELECT document_version, state, is_latest FROM documents ORDER BY 1") == [
        ("v1", "ACTIVE", True),
        ("v2", "DELETED", False),
    ]
    assert rows(
        db,
        "SELECT document_version, status, is_latest, count(*) FROM chunks GROUP BY 1, 2, 3 "
        "ORDER BY 1",
    )[0][:3] == ("v1", "ACTIVE", True)
    assert {
        r[0]
        for r in rows(
            db, "SELECT DISTINCT document_version FROM chunks WHERE status = 'ACTIVE' AND is_latest"
        )
    } == {"v1"}
    assert any_hit(db)


def test_delete_the_only_version_leaves_nothing_searchable(db):
    put(db, "handbook_pdf")
    with connect(db) as conn:
        result = delete(conn, "DOC001", "v1")
    assert result.promoted is None
    assert rows(db, "SELECT state FROM documents") == [("DELETED",)]
    nothing_searchable(db)


def test_deleting_a_superseded_version_promotes_nothing(db):
    put(db, "handbook_pdf")
    put(db, "handbook_pdf_v2")
    with connect(db) as conn:
        result = delete(conn, "DOC001", "v1")
    assert result.promoted is None
    assert rows(db, "SELECT document_version, state FROM documents ORDER BY 1") == [
        ("v1", "DELETED"),
        ("v2", "ACTIVE"),
    ]


def test_deleting_all_versions_never_promotes(db):
    put(db, "handbook_pdf")
    put(db, "handbook_pdf_v2")
    with connect(db) as conn:
        assert delete(conn, "DOC001").promoted is None
    nothing_searchable(db)


def test_promotion_skips_deleted_and_failed_versions(db):
    put(db, "handbook_pdf")  # v1
    put(db, "handbook_pdf_v2")  # v2 active, v1 superseded
    with connect(db) as conn:
        conn.execute(
            "UPDATE documents SET state = 'EMBED_FAILED', error_code = 'B_EMBED_FAILED', "
            "failed_at = now() WHERE document_version = 'v1'"
        )
        conn.execute("UPDATE chunks SET status = 'EMBED_FAILED' WHERE document_version = 'v1'")
        conn.commit()
        result = delete(conn, "DOC001", "v2")
    assert result.promoted is None  # v1 is a failed attempt, not a previous good version
    nothing_searchable(db)
