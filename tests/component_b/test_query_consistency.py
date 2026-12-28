"""Consistent query embedding, deadlines, the error envelope and concealment
(docs/component_b.md section 27)."""

import logging
import time

import psycopg
import pytest

from component_b import facade
from component_b.contracts import ErrorCode, SearchContext
from component_b.embedder import EMBEDDING_VERSION, InMemoryEmbeddingCache
from component_b.embedder import embedder as embedder_module
from component_b.embedder import model as model_module
from component_b.errors import BException
from component_b.facade import search
from component_b.store import ingest
from scripts import reembed
from tests.component_b.helpers import FakeModel, load_fixture

TENANT = "TENANT_ACME"
READER = ["group:all-employees"]
NEXT_DIM = 768
NEXT = reembed.next_active("fake/next-model", "rev2")


def ctx(principals=None, deadline_ms=10_000, request_id="req-q"):
    return SearchContext(
        tenant_id=TENANT,
        principals=principals or READER,
        request_id=request_id,
        deadline_ms=deadline_ms,
    )


@pytest.fixture
def world(db, monkeypatch):
    """DOC001 readable by all employees. The loaded models are fakes: 384 dimensions for the
    built-in embedding, 768 for the next one."""
    monkeypatch.setattr(embedder_module, "get_model", lambda: FakeModel())
    monkeypatch.setattr(model_module, "named_model", lambda *_: FakeModel(dim=NEXT_DIM))
    facade.configure(db)
    record, manifest = load_fixture("handbook_pdf")
    access = {**(record.access_context or {}), "allowed_groups": ["all-employees"]}
    record = record.model_copy(update={"access_context": access})
    ingest(record, manifest, db, model=FakeModel(), cache=InMemoryEmbeddingCache())
    yield db
    facade.configure(None)


@pytest.fixture
def next_ready(world):
    """The next embedding is backfilled and indexed, but not yet active."""
    job = reembed.Backfill(world, FakeModel(dim=NEXT_DIM), NEXT.version)
    job.run()
    assert job.error is None and job.done_count == job.total > 0
    reembed.build_next_index(world)
    return world


def switch(dsn, to_next: bool) -> None:
    """Flip the active embedding the way another process does: the facade's cache is not told."""
    if to_next:
        reembed.set_active(dsn, NEXT)
    else:
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute("DELETE FROM index_config WHERE key = 'active_embedding'")


def failure(call) -> BException:
    with pytest.raises(BException) as exc:
        call()
    return exc.value


def assert_enveloped(error, request_id="req-q"):
    assert error.request_id == request_id
    assert error.index_version and "|bm25-v1|gen:" in error.index_version
    assert isinstance(error.took_ms, int) and error.took_ms >= 0


# --- consistent query embedding ---------------------------------------------------------------


def test_embed_query_versioned_labels_the_vector_with_the_model_that_made_it(next_ready):
    first = facade.embed_query_versioned("leave")
    assert (first.embedding_version, len(first.vector)) == (EMBEDDING_VERSION, 384)
    switch(next_ready, True)
    second = facade.embed_query_versioned("leave")  # no 5 s cache: it reads the database
    assert (second.embedding_version, len(second.vector)) == (NEXT.version, NEXT_DIM)
    assert facade.embed_query("leave") == second.vector  # the old function still works


def test_a_switch_between_embedding_and_search_is_a_retryable_mismatch(next_ready):
    facade.keyword_search(ctx(), "leave")  # warm the cache with the old version
    q = facade.embed_query_versioned("leave")
    switch(next_ready, True)

    call = lambda: facade.vector_search(  # noqa: E731
        ctx(), q.vector, k=5, embedding_version=q.embedding_version
    )
    error = failure(call).error
    assert error.error_code == ErrorCode.B_EMBEDDING_VERSION_MISMATCH
    assert error.retryable is True
    assert_enveloped(error)
    assert error.index_version.startswith(NEXT.version)

    again = facade.embed_query_versioned("leave")  # the caller re-embeds
    response = facade.vector_search(
        ctx(), again.vector, k=5, embedding_version=again.embedding_version
    )
    assert response.embedding_version == NEXT.version and response.results


def test_vector_search_text_never_mismatches_when_the_model_switches_mid_request(
    next_ready, monkeypatch
):
    real = search._embed_for
    active_is_next = False

    def embed_then_switch(active, text, model, **kwargs):
        nonlocal active_is_next
        vector = real(active, text, model, **kwargs)
        active_is_next = not active_is_next
        switch(next_ready, active_is_next)  # between the embedding and the query
        return vector

    monkeypatch.setattr(search, "_embed_for", embed_then_switch)
    for i in range(4):
        response = facade.vector_search_text(ctx(), "leave", k=5)
        served = NEXT.version if i % 2 else EMBEDDING_VERSION  # what was active at the start
        assert response.embedding_version == served
        assert response.results
        assert {r.chunk.embedding_version for r in response.results} == {served}


def test_one_request_reads_the_active_version_once(next_ready, monkeypatch):
    real = search._require_index_ready

    def switch_then_check(conn, active):
        switch(next_ready, True)  # after the version was read, before the vector query
        return real(conn, active)

    q = facade.embed_query_versioned("leave")
    monkeypatch.setattr(search, "_require_index_ready", switch_then_check)
    response = facade.vector_search(ctx(), q.vector, k=5, embedding_version=q.embedding_version)
    assert response.embedding_version == EMBEDDING_VERSION and response.results


def test_vector_search_text_equals_embed_then_search(world):
    q = facade.embed_query_versioned("annual leave")
    two_steps = facade.vector_search(ctx(), q.vector, k=5, embedding_version=q.embedding_version)
    one_step = facade.vector_search_text(ctx(), "annual leave", k=5)
    assert one_step.results == two_steps.results
    assert one_step.index_version == two_steps.index_version


# --- input checks and deadlines ----------------------------------------------------------------


def no_database(monkeypatch):
    monkeypatch.setattr(search.db, "connect", lambda **_: pytest.fail("query ran"))
    monkeypatch.setattr(search.db, "connect_audit", lambda: (_ for _ in ()).throw(OSError()))


@pytest.mark.parametrize("k", [0, 201])
def test_k_outside_1_to_200_is_refused_before_any_query(k, monkeypatch):
    no_database(monkeypatch)
    for call in (
        lambda: facade.vector_search_text(ctx(), "leave", k),
        lambda: facade.vector_search(ctx(), [0.0] * 384, k),
        lambda: facade.keyword_search(ctx(), "leave", k),
    ):
        error = failure(call).error
        assert error.error_code == ErrorCode.B_INVALID_REQUEST
        assert_enveloped(error)


def test_bad_values_are_refused_before_any_query(monkeypatch):
    no_database(monkeypatch)
    zero = SearchContext.model_construct(
        tenant_id=TENANT, principals=READER, request_id="req-q", deadline_ms=0
    )
    for call in (
        lambda: facade.vector_search(ctx(), ["x"]),
        lambda: facade.vector_search(ctx(), [float("nan")]),
        lambda: facade.vector_search(ctx(), [0.0], embedding_version=3),
        lambda: facade.vector_search_text(ctx(), "  "),
        lambda: facade.vector_search_text(ctx(), None),
        lambda: facade.embed_query_versioned(""),
        lambda: facade.keyword_search(zero, "leave"),
    ):
        failure(call)


def every_call(context, chunk_id="x"):
    return {
        "keyword_search": lambda: facade.keyword_search(context, "leave"),
        "vector_search": lambda: facade.vector_search(context, [0.1] * 384),
        "vector_search_text": lambda: facade.vector_search_text(context, "leave"),
        "get_chunks": lambda: facade.get_chunks(context, [chunk_id]),
        "get_origins": lambda: facade.get_origins(context, [chunk_id]),
        "get_parent": lambda: facade.get_parent(context, chunk_id),
        "get_neighbors": lambda: facade.get_neighbors(context, chunk_id),
        "lookup_by_revision": lambda: facade.lookup_by_revision(context, [("d", "v1", "g")]),
    }


@pytest.mark.parametrize("op", sorted(every_call(None)))
def test_a_tiny_deadline_is_b_timeout(world, op):
    error = failure(every_call(ctx(deadline_ms=1))[op]).error
    assert (error.error_code, error.retryable) == (ErrorCode.B_TIMEOUT, True)
    assert_enveloped(error)


def test_slow_embedding_counts_against_the_deadline(world, monkeypatch):
    real = search._embed_for

    def slow(*args, **kwargs):
        time.sleep(0.6)
        return real(*args, **kwargs)

    monkeypatch.setattr(search, "_embed_for", slow)
    error = failure(lambda: facade.vector_search_text(ctx(deadline_ms=500), "leave")).error
    assert error.error_code == ErrorCode.B_TIMEOUT
    assert error.took_ms >= 500


def test_a_late_result_is_never_returned(world, monkeypatch):
    real = search._verified

    def slow(*args):
        time.sleep(0.6)  # after the last query
        return real(*args)

    monkeypatch.setattr(search, "_verified", slow)
    error = failure(lambda: facade.keyword_search(ctx(deadline_ms=500), "leave")).error
    assert (error.error_code, error.retryable) == (ErrorCode.B_TIMEOUT, True)
    with psycopg.connect(world) as conn:
        assert conn.execute(
            "SELECT status, error_code, returned_chunk_ids FROM search_audit"
        ).fetchall() == [("error", "B_TIMEOUT", [])]


def test_the_remaining_deadline_is_recomputed_before_each_query(world, monkeypatch):
    timeouts: list[int] = []
    real = psycopg.Connection.execute

    def record(self, query, params=None, **kw):
        if "'statement_timeout', %s" in str(query):
            timeouts.append(int(params[0]))
            time.sleep(0.01)
        return real(self, query, params, **kw)

    monkeypatch.setattr(psycopg.Connection, "execute", record)
    facade.vector_search_text(ctx(deadline_ms=5000), "leave", k=200)
    assert len(timeouts) >= 4 and timeouts == sorted(timeouts, reverse=True)
    assert timeouts[0] <= 5000 and timeouts[-1] < timeouts[0]


# --- the response and error envelope ------------------------------------------------------------


def test_every_response_has_request_id_index_version_and_took_ms(world):
    chunk = facade.keyword_search(ctx(), "leave").results[0].chunk
    ref = (chunk.document_id, chunk.document_version, chunk.generation_id)
    for response in (
        facade.keyword_search(ctx(), "leave"),
        facade.vector_search(ctx(), [0.1] * 384),
        facade.vector_search_text(ctx(), "leave"),
        facade.keyword_search(ctx(), "zzzz"),
        facade.lookup_by_revision(ctx(), [ref]),
    ):
        assert response.request_id == "req-q" and response.took_ms >= 0
        version, bm25, generations = response.index_version.rsplit("|", 2)
        assert version == response.embedding_version == EMBEDDING_VERSION
        assert bm25 == "bm25-v1" and generations.startswith("gen:")
    assert facade.keyword_search(ctx(), "zzzz").index_version.endswith("|gen:none")
    assert not facade.keyword_search(ctx(), "leave").index_version.endswith("|gen:none")


@pytest.mark.parametrize("op", sorted(every_call(None)))
def test_an_unexpected_exception_leaves_as_a_safe_error(world, monkeypatch, op):
    def boom(*_, **__):
        raise RuntimeError("SECRET row text postgresql://u:pw@host")

    monkeypatch.setattr(search, "_verified", boom)
    raised = failure(every_call(ctx())[op])
    error = raised.error
    assert error.error_code == ErrorCode.B_BACKEND_UNAVAILABLE and error.retryable is False
    assert error.message == "internal error: RuntimeError"
    assert raised.__cause__ is None and raised.__suppress_context__
    assert_enveloped(error)


def test_errors_without_a_context_still_carry_the_fields(monkeypatch):
    no_database(monkeypatch)
    for op, call in every_call(None).items():
        error = failure(call).error
        assert error.error_code == ErrorCode.B_CONTEXT_REQUIRED, op
        assert_enveloped(error, request_id="unknown")


def test_an_embedding_failure_is_a_safe_error(world, monkeypatch):
    def broken():
        raise OSError("/home/someone/models: SECRET")

    monkeypatch.setattr(embedder_module, "get_model", broken)
    for call in (
        lambda: facade.embed_query_versioned("leave"),
        lambda: facade.embed_query("leave"),
    ):
        error = failure(call).error
        assert (error.error_code, error.retryable) == (ErrorCode.B_EMBED_FAILED, True)
        assert "SECRET" not in error.message
        assert_enveloped(error, request_id="unknown")


# --- concealment ---------------------------------------------------------------------------------


@pytest.fixture
def sections(world):
    """Adds a table long enough that one section has several child chunks."""
    record, manifest = load_fixture("table_25_rows")
    access = {**(record.access_context or {}), "allowed_groups": ["all-employees"]}
    record = record.model_copy(update={"access_context": access})
    ingest(record, manifest, world, model=FakeModel(), cache=InMemoryEmbeddingCache())
    return world


def family(dsn) -> list[str]:
    """Chunk ids of one section that has several children, in reading order."""
    with psycopg.connect(dsn) as conn:
        return conn.execute(
            "SELECT array_agg(chunk_id ORDER BY ordinal) FROM chunks GROUP BY parent_id "
            "HAVING count(*) > 1 ORDER BY parent_id LIMIT 1"
        ).fetchone()[0]


def restrict(dsn, chunk_id, groups):
    """Give one chunk its own ACL. Ingestion cannot do this (ACLs are per document): it stands
    for drift, a partial update or a future per-section ACL."""
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(
            "UPDATE chunks SET access_control = %s WHERE chunk_id = %s", (groups, chunk_id)
        )


def test_a_forbidden_sibling_means_no_parent_at_all(sections):
    # another tenant's sibling needs no case: the generation foreign key makes it impossible
    world = sections
    allowed, forbidden = family(world)[:2]
    parent = facade.get_parent(ctx(), allowed)
    secret = facade.get_chunks(ctx(), [forbidden])[0].text
    assert secret.splitlines()[-1] in parent.text  # the section really contains it

    restrict(world, forbidden, ["group:hr"])
    assert facade.get_parent(ctx(), allowed) is None
    assert facade.get_chunks(ctx(), [forbidden]) == []
    assert forbidden not in [c.chunk_id for c in facade.get_neighbors(ctx(), allowed, 20, 20)]
    assert facade.get_neighbors(ctx(), forbidden) == []
    assert [c.chunk_id for c in facade.get_chunks(ctx(), [allowed])] == [allowed]


def test_a_caller_who_sees_every_sibling_still_gets_the_parent(sections):
    world = sections
    allowed, other = family(world)[:2]
    restrict(world, other, ["group:hr"])
    assert facade.get_parent(ctx(["group:all-employees", "group:hr"]), allowed) is not None


def test_audit_table_and_logs_hold_no_chunk_text(sections, caplog):
    world = sections
    caplog.set_level(logging.DEBUG, logger="component_b")
    with psycopg.connect(world) as conn:
        texts = [r[0] for r in conn.execute("SELECT text FROM chunks")]
        texts += [r[0] for r in conn.execute("SELECT text FROM parent_chunks")]
    allowed, forbidden = family(world)[:2]
    for call in every_call(ctx(), allowed).values():
        call()
    restrict(world, forbidden, ["group:hr"])
    facade.get_parent(ctx(), allowed)
    failure(lambda: facade.vector_search(ctx(), [0.1] * 5))

    with psycopg.connect(world) as conn:
        rows = [r[0] for r in conn.execute("SELECT row_to_json(a)::text FROM search_audit a")]
    assert len(rows) >= 10
    dump = "\n".join(rows) + "\n" + caplog.text
    for text in texts:
        for line in text.splitlines():
            if len(line) > 20:
                assert line not in dump
