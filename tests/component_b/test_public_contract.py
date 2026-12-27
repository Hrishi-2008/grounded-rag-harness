"""The public side of the facade: canonical principals, indistinguishable denial, the registry
lookup and the golden fixtures (docs/component_b.md section 26)."""

import json
from functools import partial
from pathlib import Path

import jsonschema
import psycopg
import pytest

from component_b import facade
from component_b.contracts import MAX_LOOKUP_ITEMS, ErrorCode, SearchContext
from component_b.embedder import InMemoryEmbeddingCache
from component_b.errors import BException
from component_b.lifecycle import delete
from component_b.store import connect, ingest
from scripts.make_facade_fixtures import OUT_DIR, build, render
from tests.component_b.helpers import FakeModel, load_fixture

ROOT = Path(__file__).parents[2]
SCHEMAS = ROOT / "contracts" / "schemas"
TENANT = "TENANT_ACME"


def ctx(*principals, tenant=TENANT, request_id="req-c", **kw):
    return SearchContext(
        tenant_id=tenant,
        principals=list(principals or ["group:all-employees"]),
        request_id=request_id,
        deadline_ms=10_000,
        **kw,
    )


def put(dsn, name, groups, **update):
    record, manifest = load_fixture(name)
    access = {**(record.access_context or {}), "allowed_groups": groups}
    record = record.model_copy(update={"access_context": access, **update})
    return ingest(record, manifest, dsn, model=FakeModel(), cache=InMemoryEmbeddingCache())


@pytest.fixture
def world(db):
    """DOC001 readable by all employees, DOC003 by HR only."""
    facade.configure(db)
    public = put(db, "handbook_pdf", ["all-employees"])
    secret = put(db, "pay_txt", ["hr"])
    yield db, public, secret
    facade.configure(None)


def chunk_ids(dsn, document_id):
    with psycopg.connect(dsn) as conn:
        sql = "SELECT chunk_id FROM chunks WHERE document_id = %s ORDER BY chunk_id"
        return [r[0] for r in conn.execute(sql, (document_id,))]


def ref(result, chunk_ids=None, **change):
    return {
        "document_id": result.document_id,
        "document_version": result.document_version,
        "generation_id": result.generation_id,
        "chunk_ids": chunk_ids,
    } | change


# --- principals -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "principals",
    [["hr"], [""], ["  "], ["group:"], [" group:hr"], ["group:hr "], ["Group:hr"],
     ["team:hr"], ["group:all-employees", "hr"], []],
)  # fmt: skip
def test_non_canonical_principals_are_refused_before_any_query(principals, monkeypatch):
    from component_b.facade import search

    monkeypatch.setattr(search.db, "connect", lambda: pytest.fail("query ran"))
    monkeypatch.setattr(search.db, "connect_audit", lambda: (_ for _ in ()).throw(OSError()))
    bad = SearchContext.model_construct(
        tenant_id=TENANT, principals=principals, request_id="r-1", deadline_ms=1000
    )
    item = ("DOC001", "v1", "g")
    for call in (
        lambda: facade.keyword_search(bad, "leave"),
        lambda: facade.vector_search(bad, [0.0]),
        lambda: facade.get_chunks(bad, ["x"]),
        lambda: facade.get_parent(bad, "x"),
        lambda: facade.get_neighbors(bad, "x"),
        lambda: facade.get_origins(bad, ["x"]),
        lambda: facade.lookup_by_revision(bad, [item]),
    ):
        with pytest.raises(BException) as exc:
            call()
        error = exc.value.error
        assert (error.error_code, error.retryable) == (ErrorCode.B_INVALID_REQUEST, False)
        assert error.stage == "M6_facade" and error.request_id == "r-1"


def test_canonical_principals_are_matched_exactly(world):
    hr = chunk_ids(world[0], "DOC003")
    assert facade.get_chunks(ctx("group:hr"), hr)
    for other in ("user:hr", "role:hr", "group:HR", "group:hr-team"):
        assert facade.get_chunks(ctx(other), hr) == []
    assert facade.get_chunks(ctx("user:ravi", "role:engineer", "group:hr"), hr)


def test_deadline_must_be_a_positive_integer():
    for bad in (0, -1, 1.5, "100", True, None):
        with pytest.raises(ValueError):
            SearchContext(
                tenant_id=TENANT, principals=["group:hr"], request_id="r", deadline_ms=bad
            )


def test_the_callers_trace_id_reaches_the_audit_row(world):
    facade.keyword_search(ctx(trace_id="TRACE-42"), "leave")
    with psycopg.connect(world[0]) as conn:
        assert conn.execute("SELECT trace_id FROM search_audit").fetchall() == [("TRACE-42",)]


# --- indistinguishable denial -----------------------------------------------------------------


def calls_for(chunk_id):
    return {
        "get_chunks": lambda c: facade.get_chunks(c, [chunk_id]),
        "get_parent": lambda c: facade.get_parent(c, chunk_id),
        "get_neighbors": lambda c: facade.get_neighbors(c, chunk_id, 5, 5),
        "get_origins": lambda c: facade.get_origins(c, [chunk_id]),
    }


def trace(dsn, monkeypatch, call):
    """(result, SQL statements run, audit row) of one call."""
    statements: list[str] = []
    real = psycopg.Connection.execute

    def record(self, query, *a, **k):
        statements.append(str(query))
        return real(self, query, *a, **k)

    with monkeypatch.context() as m:
        m.setattr(psycopg.Connection, "execute", record)
        result = call()
    if hasattr(result, "took_ms"):  # timing is the one field allowed to differ
        result = result.model_copy(update={"took_ms": 0})
    with psycopg.connect(dsn) as conn:
        audit = conn.execute(
            "SELECT returned_chunk_ids, acl_dropped, status, error_code FROM search_audit "
            "ORDER BY audit_id DESC LIMIT 1"
        ).fetchone()
    return result, statements, audit


@pytest.mark.parametrize("op", sorted(calls_for("x")))
def test_unknown_and_forbidden_ids_are_indistinguishable(world, monkeypatch, op):
    db, _, _ = world
    secret = chunk_ids(db, "DOC003")
    reader, stranger = ctx(), ctx("group:hr", tenant="TENANT_OTHER")
    facade.get_chunks(reader, ["warm-up"])  # the active-embedding cache
    facade.get_chunks(reader, ["warm-up"])

    unknown = trace(db, monkeypatch, lambda: calls_for("no-such-chunk")[op](reader))
    assert unknown[0] in (None, []) and unknown[2] == ([], 0, "ok", None)
    for chunk_id in secret:
        for who in (reader, stranger):
            hidden = partial(calls_for(chunk_id)[op], who)
            assert trace(db, monkeypatch, hidden) == unknown
    with connect(db) as conn:  # deleted looks the same too
        delete(conn, "DOC003", tenant_id=TENANT)
    assert trace(db, monkeypatch, lambda: calls_for(secret[0])[op](ctx("group:hr"))) == unknown


# --- registry lookup ----------------------------------------------------------------------------


def test_lookup_returns_records_and_origins_of_allowed_items_only(world):
    db, public, secret = world
    want = chunk_ids(db, "DOC001")[::-1]
    response = facade.lookup_by_revision(ctx(), [ref(secret), ref(public, want)])
    (item,) = response.items
    assert item.generation_id == public.generation_id
    assert [c.chunk.chunk_id for c in item.chunks] == want  # request order
    for c in item.chunks:
        assert c.chunk.generation_id == c.origin.generation_id == public.generation_id
        assert c.origin.chunk_id == c.chunk.chunk_id
    assert set(response.model_dump()) == {
        "schema_version", "request_id", "index_version", "embedding_version", "items", "took_ms",
    }  # fmt: skip

    everything = facade.lookup_by_revision(ctx("group:hr", "group:all-employees"), [ref(secret)])
    assert [c.chunk.chunk_id for c in everything.items[0].chunks]
    # a tuple works too, with or without chunk_ids
    as_tuple = ("DOC001", "v1", public.generation_id)
    assert len(facade.lookup_by_revision(ctx(), [as_tuple]).items[0].chunks) == len(want)


def test_lookup_cannot_tell_forbidden_unknown_and_stale_apart(world, monkeypatch):
    db, public, secret = world
    facade.get_chunks(ctx(), ["warm-up"])
    facade.get_chunks(ctx(), ["warm-up"])

    def ask(item, who=None):
        return trace(db, monkeypatch, lambda: facade.lookup_by_revision(who or ctx(), [item]))

    unknown = ask(ref(public, generation_id="0" * 64))
    assert unknown[0].items == [] and unknown[2] == ([], 0, "ok", None)
    assert ask(ref(secret)) == unknown
    assert ask(ref(public, document_version="v9")) == unknown
    assert ask(ref(public), ctx(tenant="TENANT_OTHER")) == unknown
    # a chunk id of a forbidden document under an allowed revision
    assert ask(ref(public, chunk_ids(db, "DOC003")[:1]))[0] == unknown[0]

    # a replaced generation is gone, even for someone who could read it
    record, _ = load_fixture("handbook_pdf")
    later = record.provenance.model_copy(
        update={"ingested_at": record.provenance.ingested_at.replace(year=2030)}
    )
    newer = put(db, "handbook_pdf", ["all-employees", "hr"], provenance=later)
    assert newer.status == "replaced"
    assert ask(ref(public))[0] == unknown[0]
    assert facade.lookup_by_revision(ctx(), [ref(newer)]).items


@pytest.mark.parametrize(
    "items",
    [None, [], "x", [("a",)], [{"document_id": "d"}], [("d", "v1", "g", [])],
     [("d", "v1", "g")] * (MAX_LOOKUP_ITEMS + 1)],
)  # fmt: skip
def test_lookup_refuses_bad_items(world, items):
    with pytest.raises(BException) as exc:
        facade.lookup_by_revision(ctx(), items)
    assert exc.value.error_code == ErrorCode.B_INVALID_REQUEST


def test_lookup_never_truncates(world, monkeypatch):
    from component_b.facade import search

    monkeypatch.setattr(search, "MAX_LOOKUP_CHUNKS", 1)
    with pytest.raises(BException) as exc:
        facade.lookup_by_revision(ctx(), [ref(world[1])])
    assert exc.value.error_code == ErrorCode.B_INVALID_REQUEST


# --- golden fixtures ------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def live(pg_dsn):
    """The fixtures as today's facade produces them."""
    return build(pg_dsn)


def saved() -> dict[str, dict]:
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in OUT_DIR.glob("*.json")}


def test_fixtures_are_current(live):
    assert sorted(saved()) == sorted(live), "run python scripts/make_facade_fixtures.py"
    for name, fixture in live.items():
        text = (OUT_DIR / f"{name}.json").read_text(encoding="utf-8")
        assert text == render(fixture), f"{name}.json is stale: run make_facade_fixtures.py"


def _validate(value, schema_name):
    if isinstance(schema_name, list):
        assert isinstance(value, list) and value
        for v in value:
            _validate(v, schema_name[0])
        return
    path = SCHEMAS / f"{schema_name}.schema.json"
    jsonschema.validate(value, json.loads(path.read_text(encoding="utf-8")))


@pytest.mark.parametrize("name", sorted(saved()))
def test_every_fixture_validates_against_the_exported_schemas(name):
    fixture = saved()[name]
    for part, schema_name in fixture["schemas"].items():
        _validate(fixture[part], schema_name)


def _keys(value, prefix=""):
    """Every non-null path, e.g. results[].chunk.metadata.access_control."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _keys(v, f"{prefix}.{k}" if prefix else k)
    elif isinstance(value, list):
        for v in value:
            yield from _keys(v, prefix + "[]")
    if value is not None:
        yield prefix


def test_fields_c_needs_and_the_required_cases_are_present():
    fixtures = saved()
    response = fixtures["vector_search"]["response"]
    paths = set(_keys(response))
    for field in (
        "chunk.metadata.access_control", "chunk.metadata.source_block_ids",
        "chunk.metadata.effective_date", "chunk.page_start", "chunk.page_end", "chunk.locator",
        "chunk.embedding_version", "chunk.generation_id", "chunk.chunk_id",
    ):  # fmt: skip
        assert f"results[].{field}" in paths, field
    chunks = [r["chunk"] for r in response["results"]]
    assert response["schema_version"] == "component-b.search.v1"
    assert any(c["page_start"] and c["chunk_type"] == "text" for c in chunks)
    assert any(c["page_start"] is None and c["locator"] for c in chunks)
    assert any(c["chunk_type"] == "table" and c["char_start"] is None for c in chunks)
    assert fixtures["empty_result"]["response"]["results"] == []
    errors = {f["error"]["error_code"]: f["error"] for f in fixtures.values() if "error" in f}
    assert sorted(errors) == [
        "B_BACKEND_UNAVAILABLE", "B_CONTEXT_REQUIRED", "B_EMBEDDING_VERSION_MISMATCH",
        "B_INVALID_REQUEST", "B_TIMEOUT",
    ]  # fmt: skip
    assert errors["B_TIMEOUT"]["retryable"] is True
    for error in errors.values():
        assert "leave" not in error["message"].lower() and "127.0.0.1" not in error["message"]
