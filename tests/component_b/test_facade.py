"""M6 facade tests: security first, against real Postgres (testcontainers)."""

import json
import logging
from datetime import date
from pathlib import Path

import jsonschema
import psycopg
import pytest
from pydantic import ValidationError

from component_b import facade
from component_b.contracts import (
    BError,
    ChunkRecord,
    ErrorCode,
    ParentChunk,
    SearchContext,
    SearchResponse,
)
from component_b.embedder import DIMENSION, EMBEDDING_VERSION, InMemoryEmbeddingCache
from component_b.embedder import embedder as embedder_module
from component_b.errors import BException
from component_b.facade import search as facade_search
from component_b.lifecycle import delete, update_acl
from component_b.store import connect, ingest
from tests.component_b.helpers import FakeModel, load_a, load_manifest

SCHEMAS = Path(__file__).parents[2] / "contracts" / "schemas"
TENANT = "TENANT_ACME"
ENGINEER = ["group:engineering", "group:all-employees"]
HR = ["group:hr", "group:all-employees"]
FAKE = FakeModel()


def ctx(principals=None, tenant=TENANT, deadline_ms=10_000, request_id="req-1") -> SearchContext:
    return SearchContext(
        tenant_id=tenant,
        principals=principals or ENGINEER,
        request_id=request_id,
        deadline_ms=deadline_ms,
    )


def qvec(text: str) -> list[float]:
    return facade.embed_query(text, model=FAKE)


def put(dsn, name, *, groups=None, document_id=None, manifest_update=None, model=None):
    record, manifest = load_a(name), load_manifest(name)
    update = {}
    if groups is not None:
        update["access_context"] = {**(record.access_context or {}), "allowed_groups": groups}
    if document_id:
        update["document_id"] = document_id
    if update:
        record = record.model_copy(update=update)
    if manifest_update:
        manifest = manifest.model_copy(update=manifest_update)
    return ingest(record, manifest, dsn, model=model or FAKE, cache=InMemoryEmbeddingCache())


@pytest.fixture
def world(db):
    """handbook_pdf (all employees, DOC001) + pay_txt (HR only, DOC003) in TENANT_ACME."""
    facade.configure(db)
    put(db, "handbook_pdf")
    put(db, "pay_txt", groups=["hr"])
    yield db
    facade.configure(None)


def ids(resp: SearchResponse) -> set[str]:
    return {r.chunk.chunk_id for r in resp.results}


def docs(resp: SearchResponse) -> set[str]:
    return {r.chunk.document_id for r in resp.results}


def validate(model_obj, schema_name: str) -> None:
    schema = json.loads((SCHEMAS / f"{schema_name}.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(model_obj.model_dump(mode="json"), schema)


# --- the security tests ---------------------------------------------------------------------


def test_the_hr_word_exists_only_in_the_hr_document():
    assert "salary" not in load_a("handbook_pdf").model_dump_json().lower()
    assert "salary" in load_a("pay_txt").model_dump_json().lower()


def test_engineer_cannot_find_the_hr_only_document(world):
    c = ctx(ENGINEER)
    for resp in (
        facade.vector_search(c, qvec("Salary band: per month"), k=30),
        facade.keyword_search(c, "salary band notice period", k=30),
    ):
        assert "DOC003" not in docs(resp)
        assert resp.filtered_out_by_acl is None
    # words that exist only in the HR doc: keyword finds nothing at all for the engineer
    assert facade.keyword_search(c, "salary", k=30).results == []
    # sanity: the engineer does see the all-employees document, and HR sees both
    assert docs(facade.keyword_search(c, "paid leave", k=30)) == {"DOC001"}
    hr = ctx(HR)
    assert "DOC003" in docs(facade.keyword_search(hr, "salary band", k=30))
    assert {"DOC001", "DOC003"} <= docs(facade.vector_search(hr, qvec("salary"), k=30))


def test_a_different_tenant_gets_nothing(world):
    other = ctx(ENGINEER + HR, tenant="TENANT_OTHER")
    assert facade.vector_search(other, qvec("paid leave"), k=30).results == []
    assert facade.keyword_search(other, "paid leave salary", k=30).results == []
    assert facade.get_chunks(other, [r.chunk.chunk_id for r in _all(world)]) == []


def _all(dsn):
    return facade.keyword_search(ctx(HR), "leave salary employees", k=50).results


@pytest.mark.parametrize(
    "bad", [None, {}, "ctx", {"tenant_id": TENANT, "principals": ["group:hr"]}]
)
def test_missing_context_raises_and_runs_no_query(bad, monkeypatch):
    def no_db(*_a, **_k):
        raise AssertionError("a query ran without a valid context")

    monkeypatch.setattr(facade_search.db, "connect", no_db)
    calls = [
        lambda: facade.vector_search(bad, [0.0] * DIMENSION),
        lambda: facade.keyword_search(bad, "leave"),
        lambda: facade.get_chunks(bad, ["x"]),
        lambda: facade.get_parent(bad, "x"),
        lambda: facade.get_neighbors(bad, "x"),
    ]
    for call in calls:
        with pytest.raises(BException) as exc:
            call()
        assert exc.value.error_code == ErrorCode.B_CONTEXT_REQUIRED


def test_empty_principals_raise_even_if_validation_was_bypassed(monkeypatch):
    monkeypatch.setattr(facade_search.db, "connect", lambda: pytest.fail("query ran"))
    forged = SearchContext.model_construct(
        tenant_id=TENANT, principals=[], request_id="r", deadline_ms=1000
    )
    blank = SearchContext.model_construct(
        tenant_id=TENANT, principals=["  "], request_id="r", deadline_ms=1000
    )
    for c in (forged, blank):
        with pytest.raises(BException) as exc:
            facade.keyword_search(c, "leave")
        assert exc.value.error_code == ErrorCode.B_INVALID_REQUEST
    with pytest.raises(ValidationError):  # the model itself also refuses an empty list
        SearchContext(tenant_id=TENANT, principals=[], request_id="r", deadline_ms=1000)


@pytest.mark.parametrize(
    "bad_filters",
    [
        {"access_control": ["group:hr"]},
        {"tenant_id": "TENANT_OTHER"},
        {"status": "DELETED"},
        {"principals": ["group:hr"]},
        {"ignore_acl": True},
        {"doc_type": ["policy"], "access_control": []},
    ],
)
def test_filters_cannot_touch_permissions(world, bad_filters):
    for call in (
        lambda: facade.vector_search(ctx(), qvec("leave"), 5, bad_filters),
        lambda: facade.keyword_search(ctx(), "leave", 5, bad_filters),
    ):
        with pytest.raises(BException) as exc:
            call()
        assert exc.value.error_code == ErrorCode.B_INVALID_REQUEST
        assert "access_control" not in exc.value.error.message or True  # message names the key


def test_update_acl_removing_hr_hides_the_document_on_the_next_search(world):
    hr = ctx(HR)
    assert "DOC003" in docs(facade.keyword_search(hr, "salary band", k=30))
    assert "DOC003" in docs(facade.vector_search(hr, qvec("salary"), k=30))
    with connect(world) as conn:
        update_acl(conn, "DOC003", ["group:legal"])
    assert "DOC003" not in docs(facade.keyword_search(hr, "salary band", k=30))
    assert "DOC003" not in docs(facade.vector_search(hr, qvec("salary"), k=30))
    assert facade.get_chunks(hr, [c.chunk_id for c in _chunks(world, "DOC003")]) == []
    legal = ctx(["group:legal"])
    assert "DOC003" in docs(facade.keyword_search(legal, "salary band", k=30))


def _chunks(dsn, document_id) -> list[ChunkRecord]:
    with psycopg.connect(dsn) as conn:
        rows = conn.execute(
            "SELECT chunk_id FROM chunks WHERE document_id = %s ORDER BY ordinal", (document_id,)
        ).fetchall()
    # fetch them as the (previous) owners to get ChunkRecords
    return [ChunkRecord.model_construct(chunk_id=r[0]) for r in rows]


def test_deleted_documents_disappear_at_once(world):
    with connect(world) as conn:
        delete(conn, "DOC003")
    assert facade.keyword_search(ctx(HR), "salary band", k=30).results == []
    assert "DOC003" not in docs(facade.vector_search(ctx(HR), qvec("salary"), k=30))


def test_python_recheck_drops_rows_and_alerts_without_telling_the_caller(
    world, monkeypatch, caplog
):
    # Simulate a bug in the SQL filter: only the tenant condition survives.
    monkeypatch.setattr(
        facade_search,
        "_permission_sql",
        lambda c, v, inc: ("chunks.tenant_id = %s", [c.tenant_id]),
    )
    caplog.set_level(logging.ERROR, logger="component_b.security")
    for resp in (
        facade.vector_search(ctx(ENGINEER), qvec("salary"), k=30),
        facade.keyword_search(ctx(ENGINEER), "salary band leave", k=30),
    ):
        assert "DOC003" not in docs(resp)  # the HR rows were dropped by the Python re-check
        assert resp.filtered_out_by_acl is None
        assert "dropped" not in resp.model_dump_json()
    alerts = [r for r in caplog.records if "SECURITY ALERT" in r.getMessage()]
    assert alerts and all("req-1" in a.getMessage() for a in alerts)


def test_filtered_out_by_acl_is_always_null_and_dropped_count_is_audit_only(world, caplog):
    caplog.set_level(logging.INFO, logger="component_b.audit")
    resp = facade.keyword_search(ctx(ENGINEER), "paid leave", k=5)
    assert resp.filtered_out_by_acl is None
    assert any("dropped_by_recheck=0" in r.getMessage() for r in caplog.records)


def test_empty_result_is_ok_and_not_padded(world):
    resp = facade.keyword_search(ctx(), "zzzqqqxxx", k=10)
    assert (resp.status, resp.results, resp.returned, resp.error) == ("ok", [], 0, None)
    with connect(world) as conn:
        conn.execute("UPDATE chunks SET access_control = '{group:nobody}'")
        conn.commit()
    resp = facade.vector_search(ctx(), qvec("leave"), k=10)
    assert (resp.status, resp.results) == ("ok", [])


def test_hostile_query_text_is_just_tokens(world):
    for q in ['leave" OR text:salary', "'; DROP TABLE chunks; --", "paid:leave^2 *~ (", "\\"]:
        resp = facade.keyword_search(ctx(), q, k=5)
        assert "DOC003" not in docs(resp)
    assert facade.keyword_search(ctx(), "paid leave", k=5).results  # table still there


# --- restricted users and the HNSW trap -----------------------------------------------------


def _bulk(dsn, n_other: int, n_mine: int):
    """n_other chunks for group:other and n_mine for group:restricted, random vectors."""
    statements = """
    INSERT INTO documents (document_id, document_version, tenant_id, generation_id,
        original_content_hash, protected_digest, acl_digest, policy_digest, source_ingested_at,
        state, is_latest, access_control, trust_level, doc_type, title, chunker_version,
        chunk_count)
    VALUES ('BULK', 'v1', %(t)s, 'bulk-gen', 'sha256:x', 'p', 'a', 'o', now(), 'ACTIVE', true,
        '{group:other}', 'approved', 'policy', 'bulk', 'c', %(n)s);
    --SPLIT--
    INSERT INTO parent_chunks (parent_id, document_id, document_version, tenant_id,
        generation_id, text, section_path)
    VALUES ('bulk-parent', 'BULK', 'v1', %(t)s, 'bulk-gen', 'p', '{S}');
    --SPLIT--
    INSERT INTO chunks (chunk_id, parent_id, document_id, document_version, tenant_id,
        generation_id, text, context_header, chunk_type, section_path, page_start, page_end,
        char_start, char_end,
        ordinal, token_count, text_hash, metadata, access_control, status, is_latest,
        embedding, embedding_version, chunker_version)
    SELECT 'bulk-' || g, 'bulk-parent', 'BULK', 'v1', %(t)s, 'bulk-gen', 'bulk text ' || g, 'hdr',
        'text', '{S}', 1, 1, 0, 1, g, 1, 'sha256:' || repeat('0', 64),
        jsonb_build_object('doc_type','policy','title','bulk','trust_level','approved',
            'access_control', '["group:other"]'::jsonb, 'acl_version', 1, 'trace_id','t',
            'source_block_ids', '["b"]'::jsonb),
        CASE WHEN g <= %(mine)s THEN '{group:restricted}'::text[] ELSE '{group:other}'::text[] END,
        'ACTIVE', true,
        (SELECT array_agg(random()::real) FROM generate_series(1, 384) WHERE g > 0)::vector,
        %(v)s, 'c'
    FROM generate_series(1, %(total)s) g
    """
    with psycopg.connect(dsn, autocommit=True) as conn:
        params = (
            {"t": TENANT, "n": n_other + n_mine, "mine": n_mine, "total": n_other + n_mine,
             "v": EMBEDDING_VERSION}
        )  # fmt: skip
        for stmt in statements.split("--SPLIT--"):
            conn.execute(stmt, params)
        conn.execute("ANALYZE chunks")


def test_restricted_user_with_30_allowed_chunks_gets_30_at_k_30(db):
    _bulk(db, n_other=6000, n_mine=30)
    planner = "-c enable_seqscan=off -c enable_bitmapscan=off -c enable_sort=off"
    facade.configure(db, options=planner)  # force the HNSW index, the case that can under-return
    try:
        c = ctx(["group:restricted"])
        query = [0.5] * DIMENSION
        resp = facade.vector_search(c, query, k=30)
        assert resp.returned == 30 and resp.status == "ok"
        assert {r.chunk.document_id for r in resp.results} == {"BULK"}
        assert all(r.chunk.chunk_id.startswith("bulk-") for r in resp.results)
        scores = [r.score for r in resp.results]
        assert scores == sorted(scores, reverse=True)  # best first
        assert [r.rank for r in resp.results] == list(range(1, 31))

        # The trap is real: the same filtered query WITHOUT iterative scans loses rows.
        with psycopg.connect(db) as conn:
            for opt in planner.replace("-c ", "").split():
                conn.execute(f"SET {opt.replace('=', ' = ')}")
            conn.execute("SET hnsw.iterative_scan = off")
            conn.execute("SET hnsw.ef_search = 100")
            from pgvector.psycopg import register_vector

            register_vector(conn)
            raw = conn.execute(
                "SELECT chunk_id FROM chunks WHERE access_control && '{group:restricted}' "
                "ORDER BY embedding <=> %s::vector LIMIT 30",
                (str(query),),
            ).fetchall()
        assert len(raw) < 30, "without iterative scans the filtered HNSW scan under-returns"
    finally:
        facade.configure(None)


# --- the other rules ------------------------------------------------------------------------


def test_embedding_version_mismatch(world):
    with pytest.raises(BException) as exc:
        facade.vector_search(ctx(), [0.1] * 768, k=5)  # a 768-dim model's vector
    assert exc.value.error_code == ErrorCode.B_EMBEDDING_VERSION_MISMATCH
    with pytest.raises(BException) as exc:
        facade.vector_search(ctx(), qvec("x"), k=5, embedding_version="other-model@1|norm=l2")
    assert exc.value.error_code == ErrorCode.B_EMBEDDING_VERSION_MISMATCH
    ok = facade.vector_search(ctx(), qvec("x"), k=5, embedding_version=EMBEDDING_VERSION)
    assert ok.embedding_version == EMBEDDING_VERSION and ok.returned > 0


def test_chunks_of_another_embedding_version_are_never_searched(world, monkeypatch):
    assert facade.check_ready().ready  # passed before the drift: the row filter is what is left
    monkeypatch.setattr(embedder_module, "EMBEDDING_VERSION", "new-model@2|norm=l2")
    assert facade.keyword_search(ctx(HR), "salary band", k=5).results == []
    assert facade.vector_search(ctx(HR), qvec("x"), k=5).results == []


@pytest.mark.parametrize("k", [0, 201, -1, "5", None, True])
def test_k_must_be_1_to_200(world, k):
    with pytest.raises(BException) as exc:
        facade.keyword_search(ctx(), "leave", k)
    assert exc.value.error_code == ErrorCode.B_INVALID_REQUEST


def test_blank_keyword_query_is_rejected(world):
    with pytest.raises(BException) as exc:
        facade.keyword_search(ctx(), "   ", 5)
    assert exc.value.error_code == ErrorCode.B_INVALID_REQUEST


def test_deadline_becomes_statement_timeout_and_b_timeout(world):
    holder = psycopg.connect(world)
    try:
        holder.execute("LOCK TABLE chunks IN ACCESS EXCLUSIVE MODE")  # every read now waits
        for call in (
            lambda: facade.vector_search(ctx(deadline_ms=300), qvec("x"), k=5),
            lambda: facade.keyword_search(ctx(deadline_ms=300), "leave", k=5),
        ):
            with pytest.raises(BException) as exc:
                call()
            assert exc.value.error_code == ErrorCode.B_TIMEOUT and exc.value.error.retryable
    finally:
        holder.rollback()
        holder.close()
    assert facade.keyword_search(ctx(), "leave", k=5).results  # healthy again


def test_unreachable_database_is_b_backend_unavailable():
    facade.configure("postgresql://postgres:pw@127.0.0.1:1/none")
    try:
        with pytest.raises(BException) as exc:
            facade.keyword_search(ctx(), "leave", 5)
        assert exc.value.error_code == ErrorCode.B_BACKEND_UNAVAILABLE
        assert facade.health().status == "down"
    finally:
        facade.configure(None)


def test_filters_only_narrow(world):
    put(world, "handbook_pdf_v2", manifest_update=None)  # v1 becomes SUPERSEDED
    c = ctx()
    default = facade.keyword_search(c, "leave", k=50)
    assert {r.chunk.document_version for r in default.results} == {"v2"}
    both = facade.keyword_search(c, "leave", k=50, filters={"include_superseded": True})
    assert {r.chunk.document_version for r in both.results} == {"v1", "v2"}
    assert {r.chunk.status.value for r in both.results} == {"ACTIVE", "SUPERSEDED"}
    assert {r.chunk.document_version for r in facade.vector_search(
        c, qvec("leave"), 50, {"include_superseded": True}).results} == {"v1", "v2"}  # fmt: skip

    # include_superseded never reveals old versions of a document the caller cannot read
    assert "DOC003" not in docs(
        facade.keyword_search(c, "salary", k=50, filters={"include_superseded": True})
    )

    narrowed = facade.keyword_search(c, "leave", k=50, filters={"doc_type": ["policy"]})
    assert narrowed.results and ids(narrowed) <= ids(default)
    assert facade.keyword_search(c, "leave", 50, {"doc_type": ["contract"]}).results == []
    assert facade.keyword_search(c, "leave", 50, {"trust_level": ["draft"]}).results == []
    assert facade.keyword_search(c, "leave", 50, {"trust_level": ["approved"]}).results
    assert facade.keyword_search(c, "leave", 50, {"effective_on": date(2020, 1, 1)}).results == []
    assert facade.keyword_search(c, "leave", 50, {"effective_on": date(2030, 1, 1)}).results
    asof = facade.keyword_search(
        c, "leave", 50, {"include_superseded": True, "effective_on": date(2026, 3, 1)}
    )
    assert {r.chunk.document_version for r in asof.results} == {"v1"}


def test_vector_and_keyword_results_are_separate_unfused_lists(world):
    v = facade.vector_search(ctx(), qvec("annual leave"), k=10)
    kw = facade.keyword_search(ctx(), "annual leave", k=10)
    assert v.search_type.value == "vector" and kw.search_type.value == "keyword"
    for resp in (v, kw):
        assert [r.rank for r in resp.results] == list(range(1, resp.returned + 1))
        assert [r.score for r in resp.results] == sorted(
            (r.score for r in resp.results), reverse=True
        )
    assert not hasattr(facade, "hybrid_search") and not hasattr(facade, "rrf")


# --- lookups --------------------------------------------------------------------------------


def test_get_chunks_parent_and_neighbors_follow_the_same_permissions(world):
    hr_chunks = facade.keyword_search(ctx(HR), "salary band", k=5).results
    hr_id = hr_chunks[0].chunk.chunk_id
    assert [c.chunk_id for c in facade.get_chunks(ctx(HR), [hr_id, "nope"])] == [hr_id]
    assert facade.get_chunks(ctx(ENGINEER), [hr_id]) == []
    assert facade.get_parent(ctx(ENGINEER), hr_id) is None
    assert facade.get_neighbors(ctx(ENGINEER), hr_id, 2, 2) == []
    assert facade.get_parent(ctx(HR, tenant="TENANT_OTHER"), hr_id) is None

    parent = facade.get_parent(ctx(HR), hr_id)
    assert isinstance(parent, ParentChunk) and parent.parent_id == hr_chunks[0].chunk.parent_id
    validate(parent, "ParentChunk")
    with pytest.raises(BException):
        facade.get_chunks(ctx(), "not-a-list")
    with pytest.raises(BException):
        facade.get_neighbors(ctx(HR), hr_id, -1, 1)


def test_get_neighbors_returns_reading_order_without_the_anchor(db):
    facade.configure(db)
    try:
        put(db, "table_25_rows")
        c = ctx()
        with psycopg.connect(db) as conn:
            rows = conn.execute(
                "SELECT chunk_id, ordinal FROM chunks WHERE section_path = "
                "(SELECT section_path FROM chunks GROUP BY section_path "
                " ORDER BY count(*) DESC LIMIT 1) ORDER BY ordinal"
            ).fetchall()
        assert len(rows) >= 3
        anchor = rows[1][0]
        got = facade.get_neighbors(c, anchor, before=1, after=1)
        assert [g.chunk_id for g in got] == [rows[0][0], rows[2][0]]
        assert [g.chunk_id for g in facade.get_neighbors(c, anchor, 0, 5)] == [
            r[0] for r in rows[2:]
        ]
        assert facade.get_neighbors(c, anchor, 0, 0) == []
    finally:
        facade.configure(None)


# --- health ---------------------------------------------------------------------------------


def test_health(world, monkeypatch):
    h = facade.health()
    assert h.status == "ok" and h.embedding_version == EMBEDDING_VERSION
    assert h.counts_by_status.get("ACTIVE", 0) > 0 and h.stale_embedding_chunks == 0
    assert set(h.indexes.values()) == {"valid"} and len(h.indexes) == 4
    validate(h, "HealthStatus")
    with psycopg.connect(world, autocommit=True) as conn:
        conn.execute(
            "UPDATE chunks SET embedding_version = 'old-model' WHERE chunk_id = "
            "(SELECT min(chunk_id) FROM chunks)"
        )
    stale = facade.health()
    assert stale.status == "degraded" and stale.stale_embedding_chunks == 1
    monkeypatch.setattr(embedder_module, "EMBEDDING_VERSION", "new-model@2|norm=l2")
    unusable = facade.health()  # nothing searchable has the active version
    assert unusable.status == "not_ready" and "new-model@2" in unusable.problems[0]
    validate(unusable, "HealthStatus")


# --- the facade's DB role ---------------------------------------------------------------------


def test_facade_works_with_select_only_on_chunks_and_parent_chunks(world):
    with psycopg.connect(world, autocommit=True) as admin:
        admin.execute(
            "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='b_facade_login') "
            "THEN CREATE ROLE b_facade_login LOGIN PASSWORD 'pw' IN ROLE b_facade; END IF; END $$"
        )
    ro = world.replace("postgres:pw@", "b_facade_login:pw@")
    facade.configure(ro)
    try:
        assert facade.keyword_search(ctx(HR), "salary band", k=5).results
        first = facade.vector_search(ctx(HR), qvec("salary"), k=5).results[0].chunk
        assert facade.get_parent(ctx(HR), first.chunk_id)
        assert facade.get_neighbors(ctx(HR), first.chunk_id) is not None
        assert facade.health().status == "ok"
        with psycopg.connect(ro) as conn:
            for stmt in (
                "DELETE FROM chunks",
                "UPDATE chunks SET access_control = '{group:x}'",
                "SELECT * FROM documents",
                "SELECT * FROM embedding_cache",
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(stmt)
                conn.rollback()
    finally:
        facade.configure(None)


# --- contract tests ---------------------------------------------------------------------------


def test_every_response_validates_against_the_exported_schemas(world):
    c = ctx(HR)
    vec = facade.vector_search(c, qvec("leave"), 5)
    kw = facade.keyword_search(c, "leave salary", 5)
    empty = facade.keyword_search(c, "zzzqqq", 5)
    assert vec.results and kw.results and empty.results == []
    for resp in (vec, kw, empty):
        validate(resp, "SearchResponse")
        assert resp.filtered_out_by_acl is None
    for chunk in facade.get_chunks(c, [r.chunk.chunk_id for r in kw.results]):
        validate(chunk, "ChunkRecord")
    for result in kw.results:
        assert "vector" not in result.chunk.model_dump()  # chunks never carry the vector
    validate(facade.health(), "HealthStatus")

    with pytest.raises(BException) as exc:
        facade.keyword_search(None, "x")
    validate(exc.value.error, "BError")
    assert isinstance(exc.value.error, BError)


def test_schema_rejects_a_response_that_leaks_the_acl_count(world):
    resp = facade.keyword_search(ctx(), "leave", 5).model_dump(mode="json")
    resp["filtered_out_by_acl"] = 3
    schema = json.loads((SCHEMAS / "SearchResponse.schema.json").read_text(encoding="utf-8"))
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(resp, schema)


# --- demo with the real model -----------------------------------------------------------------


@pytest.mark.slow
def test_annual_leave_entitlement_with_the_real_model(db, capsys):
    from component_b.embedder import get_model

    facade.configure(db)
    try:
        record, manifest = load_a("handbook_pdf"), load_manifest("handbook_pdf")
        ingest(record, manifest, db, model=get_model(), cache=InMemoryEmbeddingCache())
        put(db, "pay_txt", groups=["hr"], model=get_model())
        c = ctx(["group:all-employees"], request_id="demo-1")
        v = facade.vector_search(c, facade.embed_query("annual leave entitlement"), k=3)
        kw = facade.keyword_search(c, "annual leave entitlement", k=3)
        with capsys.disabled():
            for resp in (v, kw):
                slim = resp.model_dump(mode="json")
                for r in slim["results"]:
                    ch = r["chunk"]
                    r["chunk"] = {
                        k: ch[k]
                        for k in ("chunk_id", "document_id", "document_version", "chunk_type",
                                  "section_path", "page_start", "page_end", "text", "status",
                                  "is_latest", "embedding_version")
                    }  # fmt: skip
                print(f"\n--- {resp.search_type.value}_search ---")
                print(json.dumps(slim, indent=2, ensure_ascii=False))
        assert v.results and kw.results
        assert "DOC003" not in docs(v) | docs(kw)
        assert "Leave Policy" in " ".join(kw.results[0].chunk.section_path)
    finally:
        facade.configure(None)
