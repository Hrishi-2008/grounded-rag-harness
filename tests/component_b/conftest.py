"""Component B's fixtures, visible to tests/component_b only. The store tests need real Postgres
(pgvector + pg_search) through testcontainers; they are skipped with a clear message when Docker
is not available."""

import os
import time

import psycopg
import pytest

from component_b.store import migrate

IMAGE = "paradedb/paradedb:0.28.4-pg17"


def pytest_configure(config):
    # registered here, so they exist whichever root pytest config wins when the branches merge
    config.addinivalue_line("markers", 'slow: loads the real embedding model (-m "not slow")')
    config.addinivalue_line(
        "markers", "packaging: builds the wheel and installs it outside the repo"
    )


@pytest.fixture(scope="session")
def pg_dsn():
    external = os.environ.get("B_TEST_DATABASE_URL")
    if external:
        migrate(external)
        yield external
        return
    try:
        try:
            from testcontainers.community.postgres import PostgresContainer
        except ImportError:
            from testcontainers.postgres import PostgresContainer

        container = PostgresContainer(IMAGE, username="postgres", password="pw", dbname="b_test")
        container.start()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Docker/testcontainers unavailable for {IMAGE}: {exc}")
    try:
        dsn = (
            f"postgresql://postgres:pw@{container.get_container_host_ip()}"
            f":{container.get_exposed_port(5432)}/b_test"
        )
        deadline = time.time() + 90
        while True:
            try:
                psycopg.connect(dsn, connect_timeout=3).close()
                break
            except psycopg.OperationalError:
                if time.time() > deadline:
                    raise
                time.sleep(1)
        migrate(dsn)
        yield dsn
    finally:
        container.stop()


@pytest.fixture
def db(pg_dsn):
    """Empty tables for each test (the embedding cache is kept: it is content-addressed)."""
    with psycopg.connect(pg_dsn, autocommit=True) as conn:
        conn.execute("TRUNCATE chunk_origins, chunks, parent_chunks, documents, search_audit")
        conn.execute("DELETE FROM index_config")
    from component_b.facade import readiness
    from component_b.facade.active import reset_cache

    reset_cache()
    readiness.remember(None)
    return pg_dsn
