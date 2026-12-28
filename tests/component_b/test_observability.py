"""Spans, one JSON log line per call, and the audit table (docs/component_b.md section 12)."""

import json
import logging

import psycopg
import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from component_b import facade, telemetry
from component_b.contracts import ErrorCode, SearchContext
from component_b.embedder import InMemoryEmbeddingCache
from component_b.errors import BException
from component_b.facade import db as facade_db
from component_b.store import ingest
from tests.component_b.helpers import FakeModel, load_fixture

LOG_KEYS = {
    "ts", "component", "op", "request_id", "trace_id", "tenant_id", "k", "returned",
    "acl_dropped", "embedding_version", "took_ms", "status",
}  # fmt: skip
SECRET_QUERY = "salary band confidential"
SECRET_TEXT = "Paid leave is 20 days per year"


@pytest.fixture
def spans(monkeypatch):
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(telemetry, "tracer", provider.get_tracer("test"))
    return exporter


@pytest.fixture
def world(db):
    facade.configure(db)
    record, manifest = load_fixture("handbook_pdf")
    ingest(record, manifest, db, model=FakeModel(), cache=InMemoryEmbeddingCache())
    yield db
    facade.configure(None)


def ctx(principals=None, request_id="req-obs-1"):
    return SearchContext(
        tenant_id="TENANT_ACME",
        principals=principals or ["group:all-employees"],
        request_id=request_id,
        deadline_ms=10_000,
    )


def call_lines(caplog) -> list[dict]:
    return [json.loads(r.getMessage()) for r in caplog.records if r.name == "component_b.calls"]


def test_ingest_has_a_span_per_stage_carrying_request_id_and_trace_id(db, spans):
    record, manifest = load_fixture("handbook_pdf")
    ingest(record, manifest, db, model=FakeModel(), cache=InMemoryEmbeddingCache())
    by_name = {s.name: s for s in spans.get_finished_spans()}
    stages = ["M1_enrich", "M2_chunk", "M3_embed", "M4_write_staging", "M5_activate"]
    assert {"b.ingest", *(f"b.ingest.{s}" for s in stages)} <= set(by_name)
    root = by_name["b.ingest"]
    for name in ["b.ingest", *(f"b.ingest.{s}" for s in stages)]:
        attrs = by_name[name].attributes
        assert attrs["b.request_id"] == record.ingestion_id
        assert attrs["b.trace_id"] == record.trace_id  # A's trace id joins A and B
        assert attrs["b.document_id"] == "DOC001"
        if name != "b.ingest":
            assert by_name[name].parent.span_id == root.context.span_id


def test_ingest_failure_marks_the_stage_span_and_logs_one_line(db, spans, caplog):
    caplog.set_level(logging.INFO, logger="component_b.calls")
    record, manifest = load_fixture("handbook_pdf")
    bad = manifest.model_copy(update={"access_control": []})
    with pytest.raises(BException):
        ingest(record, bad, db, model=FakeModel(), cache=InMemoryEmbeddingCache())
    failed = [s for s in spans.get_finished_spans() if s.name == "b.ingest.M1_enrich"]
    assert failed[0].attributes["b.error_code"] == "B_ACL_MISSING"
    (line,) = call_lines(caplog)
    assert line["op"] == "ingest" and line["status"] == "error"
    assert line["error_code"] == "B_ACL_MISSING" and "M1_enrich" in line["stage_ms"]


def test_ingest_log_line_has_stage_timings_and_cache_hit_rate(db, caplog):
    caplog.set_level(logging.INFO, logger="component_b.calls")
    record, manifest = load_fixture("handbook_pdf")
    ingest(record, manifest, db, model=FakeModel(), cache=InMemoryEmbeddingCache())
    (line,) = call_lines(caplog)
    assert line["status"] == "ok" and line["outcome"] == "activated"
    assert set(line["stage_ms"]) == {
        "M1_enrich",
        "M2_chunk",
        "M3_embed",
        "M4_write_staging",
        "M5_activate",
    }
    assert line["request_id"] == record.ingestion_id and line["trace_id"] == record.trace_id
    assert line["chunks"] > 0 and line["cache_hit_rate"] == 0.0


def test_each_facade_call_has_a_span_with_request_id_and_trace_id(world, spans):
    c = ctx(request_id="req-span")
    vec = facade.embed_query("leave", model=FakeModel())
    r = facade.vector_search(c, vec, k=5)
    facade.keyword_search(c, "paid leave", k=5)
    ids = [x.chunk.chunk_id for x in r.results]
    facade.get_chunks(c, ids)
    facade.get_parent(c, ids[0])
    facade.get_neighbors(c, ids[0])
    facade.health()
    got = {s.name: s for s in spans.get_finished_spans()}
    for op in ("vector_search", "keyword_search", "get_chunks", "get_parent", "get_neighbors"):
        attrs = got[f"b.facade.{op}"].attributes
        assert attrs["b.request_id"] == "req-span" and attrs["b.tenant_id"] == "TENANT_ACME"
        assert len(attrs["b.trace_id"]) == 32
        assert attrs["b.status"] == "ok"
    assert "b.facade.health" in got


def test_one_json_log_line_per_facade_call_with_the_agreed_fields(world, caplog):
    caplog.set_level(logging.INFO, logger="component_b.calls")
    vec = facade.embed_query("leave", model=FakeModel())
    facade.vector_search(ctx(request_id="r-v"), vec, k=7)
    facade.keyword_search(ctx(request_id="r-k"), "paid leave", k=3)
    q, v, k = call_lines(caplog)
    assert (q["op"], q["status"], q["request_id"]) == ("embed_query", "ok", None)
    for line, op in ((v, "vector_search"), (k, "keyword_search")):
        assert set(line) == LOG_KEYS
        assert line["op"] == op and line["component"] == "B" and line["status"] == "ok"
        assert line["tenant_id"] == "TENANT_ACME" and line["acl_dropped"] == 0
        assert line["embedding_version"].startswith("BAAI/bge-small-en-v1.5@")
        assert isinstance(line["took_ms"], int) and line["trace_id"] is None  # no SDK tracer
    assert (v["request_id"], v["k"], v["returned"]) == ("r-v", 7, 4)
    assert (k["request_id"], k["k"]) == ("r-k", 3) and 0 < k["returned"] <= 3


def test_error_calls_log_status_error_and_the_code(world, caplog):
    caplog.set_level(logging.INFO, logger="component_b.calls")
    with pytest.raises(BException):
        facade.keyword_search(None, "x")
    with pytest.raises(BException):
        facade.keyword_search(ctx(), "x", filters={"access_control": ["g"]})
    none_ctx, bad_filter = call_lines(caplog)
    assert none_ctx["status"] == "error" and none_ctx["error_code"] == "B_CONTEXT_REQUIRED"
    assert none_ctx["request_id"] is None
    assert bad_filter["error_code"] == str(ErrorCode.B_INVALID_REQUEST)


def test_acl_drops_are_counted_in_the_log_not_in_the_response(world, monkeypatch, caplog):
    from component_b.facade import search as facade_search

    monkeypatch.setattr(
        facade_search, "_permission_sql", lambda c, v, inc: ("chunks.tenant_id = %s", [c.tenant_id])
    )
    caplog.set_level(logging.INFO, logger="component_b.calls")
    resp = facade.keyword_search(ctx(["group:nobody"]), "paid leave", k=10)
    assert resp.returned == 0 and resp.filtered_out_by_acl is None
    (line,) = call_lines(caplog)
    assert line["acl_dropped"] > 0 and line["returned"] == 0


def test_no_chunk_text_or_query_text_in_any_log_record(world, caplog):
    caplog.set_level(logging.DEBUG)
    c = ctx(request_id="req-secret")
    facade.keyword_search(c, SECRET_QUERY, k=5)
    found = facade.keyword_search(c, "paid leave days", k=5)
    assert any(SECRET_TEXT in r.chunk.text for r in found.results)
    facade.vector_search(c, facade.embed_query(SECRET_QUERY, model=FakeModel()), k=5)
    facade.get_chunks(c, [r.chunk.chunk_id for r in found.results])
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert text  # something was logged
    for forbidden in (SECRET_QUERY, "salary band", SECRET_TEXT, "Paid leave", "paid leave days"):
        assert forbidden not in text


def test_query_text_goes_only_to_the_audit_table(world):
    c = ctx(["group:all-employees", "group:eng"], request_id="req-audit")
    r = facade.keyword_search(c, SECRET_QUERY, k=5, filters={"doc_type": ["policy"]})
    facade.vector_search(c, facade.embed_query("x", model=FakeModel()), k=2)
    with psycopg.connect(world) as conn:
        rows = conn.execute(
            "SELECT op, query_text, tenant_id, principals, filters, k, returned_chunk_ids, "
            "acl_dropped, status, embedding_version, request_id FROM search_audit "
            "WHERE request_id = 'req-audit' ORDER BY audit_id"
        ).fetchall()
        stored_text = conn.execute(
            "SELECT count(*) FROM search_audit WHERE query_text IS NOT NULL"
        ).fetchone()[0]
    kw, vec = rows
    assert kw[0] == "keyword_search" and kw[1] == SECRET_QUERY
    assert kw[2] == "TENANT_ACME" and kw[3] == ["group:all-employees", "group:eng"]
    assert kw[4]["doc_type"] == ["policy"] and kw[5] == 5
    assert kw[6] == [x.chunk.chunk_id for x in r.results] and kw[7] == 0 and kw[8] == "ok"
    assert vec[0] == "vector_search" and vec[1] is None  # a vector is not text
    assert stored_text == 1


def test_a_failing_audit_write_never_breaks_a_search(world, monkeypatch, caplog):
    def boom():
        raise psycopg.OperationalError("audit db down")

    monkeypatch.setattr(facade_db, "connect_audit", boom)
    caplog.set_level(logging.ERROR, logger="component_b.audit")
    assert facade.keyword_search(ctx(), "paid leave", k=3).returned > 0
    assert any("AUDIT WRITE FAILED" in r.getMessage() for r in caplog.records)


def test_facade_role_can_append_to_the_audit_table_but_not_read_or_change_it(world):
    with psycopg.connect(world, autocommit=True) as admin:
        admin.execute(
            "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='b_facade_login') "
            "THEN CREATE ROLE b_facade_login LOGIN PASSWORD 'pw' IN ROLE b_facade; END IF; END $$"
        )
    ro = world.replace("postgres:pw@", "b_facade_login:pw@")
    facade.configure(ro)
    try:
        assert facade.keyword_search(ctx(request_id="req-role"), "paid leave", k=3).returned > 0
        with psycopg.connect(ro) as conn:
            for stmt in (
                "SELECT * FROM search_audit",
                "UPDATE search_audit SET query_text = NULL",
                "DELETE FROM search_audit",
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(stmt)
                conn.rollback()
    finally:
        facade.configure(None)
    with psycopg.connect(world) as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM search_audit WHERE request_id = 'req-role'"
            ).fetchone()[0]
            == 1
        )


def test_setup_tracing_installs_a_console_provider(monkeypatch, capsys):
    monkeypatch.setattr(telemetry, "tracer", telemetry.tracer)
    monkeypatch.setattr(telemetry.trace, "set_tracer_provider", lambda provider: None)
    telemetry.setup_tracing(console=False)
    with telemetry.span("b.test", request_id="r1") as s:
        assert telemetry.current_trace_id() is not None
        assert s.is_recording()
