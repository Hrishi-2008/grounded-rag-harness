"""Startup readiness (docs/component_b.md section 29), on throwaway databases."""

import shutil
import uuid

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from component_b import facade
from component_b.contracts import ErrorCode, SearchContext
from component_b.embedder import InMemoryEmbeddingCache
from component_b.embedder import embedder as embedder_module
from component_b.errors import BException
from component_b.facade import readiness
from component_b.store import ingest, migrate
from component_b.store.migrate import migration_files
from tests.component_b.helpers import FakeModel, load_fixture


def ctx():
    return SearchContext(
        tenant_id="TENANT_ACME",
        principals=["group:all-employees"],
        request_id="req-r",
        deadline_ms=10_000,
    )


@pytest.fixture
def empty(pg_dsn):
    """A database with nothing in it, not even the extensions."""
    name = f"b_ready_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(pg_dsn, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}" TEMPLATE template0')
    dsn = make_conninfo(pg_dsn, dbname=name)
    facade.configure(dsn)
    yield dsn
    facade.configure(None)
    with psycopg.connect(pg_dsn, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE "{name}" WITH (FORCE)')


@pytest.fixture
def ready(empty):
    migrate(empty)
    return empty


def sql(dsn, statement):
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(statement)


def assert_not_ready(*expected: str):
    """check_ready, health and every read agree, and each names the problem."""
    report = facade.check_ready()
    assert not report.ready
    reasons = "; ".join(report.reasons)
    for part in expected:
        assert part in reasons
    health = facade.health()
    assert health.status == "not_ready" and health.problems == report.reasons
    for call in (
        lambda: facade.keyword_search(ctx(), "leave"),
        lambda: facade.vector_search(ctx(), [0.1] * 384),
        lambda: facade.vector_search_text(ctx(), "leave", model=FakeModel()),
        lambda: facade.get_chunks(ctx(), ["x"]),
        lambda: facade.get_origins(ctx(), ["x"]),
        lambda: facade.get_parent(ctx(), "x"),
        lambda: facade.get_neighbors(ctx(), "x"),
        lambda: facade.lookup_by_revision(ctx(), [("d", "v1", "g")]),
    ):
        with pytest.raises(BException) as exc:
            call()
        error = exc.value.error
        assert (error.error_code, error.retryable) == (ErrorCode.B_BACKEND_UNAVAILABLE, True)
        assert error.message.startswith("facade not ready: ")
        assert error.request_id == "req-r" and error.took_ms is not None


def test_a_migrated_database_is_ready(ready):
    assert facade.check_ready().model_dump() == {"ready": True, "reasons": []}
    assert facade.health().status == "ok"
    assert facade.keyword_search(ctx(), "leave").results == []


def test_a_database_without_the_extensions(empty):
    assert_not_ready("missing extension: vector, pg_search")


def test_one_missing_extension(ready):
    sql(ready, "DROP EXTENSION pg_search CASCADE")
    assert_not_ready("missing extension: pg_search")


def test_a_missing_migration_and_recovery_without_a_restart(empty, tmp_path):
    *first, last = migration_files()
    for path in first:
        shutil.copy(path, tmp_path)
    migrate(empty, tmp_path)
    assert_not_ready(last.name)  # before 010 the facade role cannot even read the list
    migrate(empty)
    assert facade.keyword_search(ctx(), "leave").results == []
    assert facade.health().status == "ok"


def test_an_unrecorded_migration_is_named(ready):
    sql(ready, "DELETE FROM schema_migrations WHERE name = '009_chunk_origins.sql'")
    assert_not_ready("migrations not applied: 009_chunk_origins.sql")


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ('{"version": "m@1"}', "not a valid embedding"),
        (
            '{"version": "m@1", "model": "m", "revision": "1", "dim": 512, '
            '"column": "embedding_next"}',
            "not a vector(512) column",
        ),
    ],
)
def test_an_unusable_active_embedding(ready, value, reason):
    sql(ready, f"INSERT INTO index_config (key, value) VALUES ('active_embedding', '{value}')")
    assert_not_ready(reason)


def test_an_active_version_nothing_was_indexed_with(ready, monkeypatch):
    record, manifest = load_fixture("handbook_pdf")
    ingest(record, manifest, ready, model=FakeModel(), cache=InMemoryEmbeddingCache())
    assert facade.check_ready().ready
    monkeypatch.setattr(embedder_module, "EMBEDDING_VERSION", "new-model@2")
    assert_not_ready("no searchable chunk has the active embedding new-model@2")


@pytest.mark.parametrize(
    ("statement", "reason"),
    [
        ("GRANT SELECT ON documents TO b_facade", "unexpected grants: SELECT on documents"),
        ("GRANT DELETE ON chunks TO b_facade", "unexpected grants: DELETE on chunks"),
        ("GRANT UPDATE (access_control) ON chunks TO b_facade", "UPDATE on chunks"),
        ("GRANT SELECT ON embedding_cache TO PUBLIC", "SELECT on embedding_cache"),
        ("GRANT CREATE ON SCHEMA public TO b_facade", "CREATE on schema public"),
        ("REVOKE SELECT ON chunk_origins FROM b_facade", "missing grants: SELECT on chunk_origins"),
    ],
)
def test_wrong_grants(ready, statement, reason):
    sql(ready, statement)
    assert_not_ready(reason)


def test_a_login_role_with_more_than_the_facade_role(ready):
    login = f"b_login_{uuid.uuid4().hex[:8]}"
    sql(ready, f"CREATE ROLE {login} LOGIN PASSWORD 'pw' IN ROLE b_facade")
    try:
        facade.configure(make_conninfo(ready, user=login, password="pw"))
        assert facade.check_ready().ready
        sql(ready, f"GRANT SELECT ON documents TO {login}")
        assert_not_ready(f"role {login} has unexpected grants: SELECT on documents")
    finally:
        facade.configure(ready)
        sql(ready, f"DROP OWNED BY {login}")
        sql(ready, f"DROP ROLE {login}")


def test_a_passed_check_is_not_repeated_on_every_search(ready, monkeypatch):
    checks = []
    real = readiness.check
    monkeypatch.setattr(readiness, "check", lambda conn: checks.append(1) or real(conn))
    for _ in range(3):
        facade.keyword_search(ctx(), "leave")
    assert len(checks) == 1
    facade.configure(ready)  # new settings: check again
    facade.keyword_search(ctx(), "leave")
    assert len(checks) == 2


def test_an_unreachable_database_is_not_ready_and_leaks_nothing():
    facade.configure("postgresql://someone:secret@127.0.0.1:1/none")
    try:
        report = facade.check_ready()
        assert report.reasons == ["database unavailable: OperationalError"]
        assert facade.health().status == "down"
    finally:
        facade.configure(None)
