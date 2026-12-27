"""Generations (docs/component_b.md section 24), against real Postgres (testcontainers).

A generation is one indexed rendition of (tenant_id, document_id, document_version). These tests
cover the IngestResult cases: activated, duplicate, replaced, rejected, quarantined.
"""

from datetime import timedelta

import psycopg
import pytest

from component_b import facade
from component_b import lifecycle as lifecycle_module
from component_b.adapters import load_component_a
from component_b.chunker import chunk
from component_b.contracts import DocumentState, ErrorCode, SearchContext
from component_b.embedder import InMemoryEmbeddingCache, embed_chunks
from component_b.errors import BException
from component_b.lifecycle import activate, delete
from component_b.metadata import enrich
from component_b.store import connect, ingest, write_staging
from tests.component_b.helpers import (
    FakeModel,
    H,
    P,
    a_record,
    default_manifest,
    load_fixture,
    load_raw,
)

S = DocumentState
ACME = "TENANT_ACME"
OTHER = "TENANT_OTHER"
QUERY = "leave policy employees"


def acl_record(groups=("hr", "engineering"), *, tenant=ACME, hours=0, name="handbook_pdf"):
    """handbook_pdf for `tenant`, readable by `groups`, as ingested `hours` after A's fixture."""
    record, manifest = load_fixture(name)
    provenance = record.provenance.model_copy(
        update={"ingested_at": record.provenance.ingested_at + timedelta(hours=hours)}
    )
    record = record.model_copy(
        update={
            "tenant_id": tenant,
            "provenance": provenance,
            "access_context": {**(record.access_context or {}), "allowed_groups": list(groups)},
        }
    )
    return record, manifest.model_copy(update={"tenant_id": tenant})


def put(dsn, record, manifest, *, model=None, cache=None, **kw):
    return ingest(
        record,
        manifest,
        dsn,
        model=model or FakeModel(),
        cache=cache if cache is not None else InMemoryEmbeddingCache(),
        **kw,
    )


def rows(dsn, sql, *args):
    with psycopg.connect(dsn) as conn:
        return conn.execute(sql, args).fetchall()


def snapshot(dsn):
    """Everything an ingest could have written."""
    return (
        rows(dsn, "SELECT count(*), max(created_at) FROM documents"),
        rows(dsn, "SELECT count(*), max(created_at) FROM chunks"),
        rows(dsn, "SELECT count(*) FROM parent_chunks"),
    )


def ctx(*principals, tenant=ACME):
    return SearchContext(
        tenant_id=tenant,
        principals=list(principals),
        request_id="req-gen",
        deadline_ms=10_000,
    )


@pytest.fixture
def served(db):
    facade.configure(db)
    yield db
    facade.configure(None)


def hits(c, text=QUERY):
    return facade.keyword_search(c, text).results


# --- 1. validate first ---------------------------------------------------------------------


def test_validation_runs_before_any_duplicate_decision(db):
    """The version is already stored, but the new input is not acceptable: it is rejected or
    quarantined, never reported as a duplicate, and the live generation is untouched."""
    record, manifest = acl_record()
    first = put(db, record, manifest)
    assert first.status == "activated"
    before = snapshot(db)

    bad_security = record.model_copy(update={"security_status": "failed"})
    with pytest.raises(BException) as exc:
        put(db, bad_security, manifest)
    assert exc.value.error_code == ErrorCode.B_SECURITY_NOT_PASSED

    wrong_tenant = manifest.model_copy(update={"tenant_id": OTHER})
    with pytest.raises(BException) as exc:
        put(db, record, wrong_tenant)
    assert exc.value.error_code == ErrorCode.B_INPUT_INVALID
    assert snapshot(db) == before  # rejected: nothing written

    nobody = manifest.model_copy(update={"access_control": ["group:nobody"]})
    result = put(db, record, nobody, raise_errors=False)
    assert result.status == "quarantined" and result.error.error_code == ErrorCode.B_ACL_MISSING
    live = rows(db, "SELECT generation_id, state FROM documents WHERE state = 'ACTIVE'")
    assert live == [(first.generation_id, "ACTIVE")]


@pytest.mark.parametrize("name", ["partial", "failed"])
def test_partial_and_outcome_inputs_are_rejected_before_any_write(db, name):
    if name == "failed":  # A's outcome record is not even a document
        with pytest.raises(BException) as exc:
            load_component_a(load_raw(name))
        assert exc.value.error_code == ErrorCode.B_UPSTREAM_INCOMPLETE
    else:
        record, manifest = load_fixture(name)
        result = put(db, record, manifest, raise_errors=False)
        assert result.status == "rejected"
        assert result.error.error_code == ErrorCode.B_UPSTREAM_INCOMPLETE
        assert result.generation_id is None
    assert rows(db, "SELECT count(*) FROM documents")[0][0] == 0
    assert rows(db, "SELECT count(*) FROM chunks")[0][0] == 0


# --- 2. decisions ------------------------------------------------------------------------


def test_same_input_twice_is_a_duplicate_and_writes_nothing(db):
    record, manifest = acl_record()
    first = put(db, record, manifest)
    before = snapshot(db)

    model = FakeModel()
    second = put(db, record, manifest, model=model)

    assert (first.status, second.status) == ("activated", "duplicate")
    assert second.generation_id == first.generation_id and second.code is not None
    assert second.code == ErrorCode.B_DUPLICATE_VERSION
    assert model.calls == []  # not even embedded
    assert snapshot(db) == before


def test_narrowed_acl_replaces_the_generation_and_cuts_off_the_removed_group(served):
    db = served
    record, manifest = acl_record(("hr", "engineering"))
    first = put(db, record, manifest)
    assert hits(ctx("group:engineering")) and hits(ctx("group:hr"))
    old_chunks = {r[0] for r in rows(db, "SELECT chunk_id FROM chunks")}

    # same bytes, same version, ACL narrowed to hr (the manifest can only narrow)
    newer, narrowed = acl_record(("hr", "engineering"), hours=1)
    narrowed = narrowed.model_copy(update={"access_control": ["group:hr"]})
    model, cache = FakeModel(), InMemoryEmbeddingCache()
    cache_warm = embed_chunks(
        chunk(enrich(record, manifest))[1], model=FakeModel(), cache=cache
    )  # the first ingest's embeddings are in the cache
    assert cache_warm
    second = put(db, newer, narrowed, model=model, cache=cache)

    assert second.status == "replaced" and second.state == S.ACTIVE and second.is_latest
    assert second.previous_generation_id == first.generation_id
    assert second.generation_id != first.generation_id
    assert model.calls == []  # a changed ACL alone reuses the cached embeddings

    # the very next search: the removed group gets nothing, the kept group still finds it
    assert hits(ctx("group:engineering")) == []
    assert facade.vector_search(ctx("group:engineering"), cache_warm[0].vector, k=5).results == []
    assert hits(ctx("group:hr"))
    new_chunks = {r[0] for r in rows(db, "SELECT chunk_id FROM chunks WHERE status = 'ACTIVE'")}
    assert new_chunks and not new_chunks & old_chunks
    assert rows(
        db, "SELECT state, replaced_by, is_latest FROM documents WHERE generation_id = %s",
        first.generation_id,
    ) == [("DELETED", second.generation_id, False)]  # fmt: skip
    assert rows(db, "SELECT DISTINCT status FROM chunks WHERE generation_id = %s",
                first.generation_id) == [("DELETED",)]  # fmt: skip
    with connect(db) as conn:
        assert lifecycle_module.reconcile(conn) == []


def test_changed_trust_level_replaces_the_generation(db):
    record, manifest = acl_record()
    first = put(db, record, manifest)
    newer, manifest2 = acl_record(hours=1)
    second = put(db, newer, manifest2.model_copy(update={"trust_level": "draft"}))
    assert second.status == "replaced" and second.previous_generation_id == first.generation_id
    assert rows(db, "SELECT trust_level FROM documents WHERE state = 'ACTIVE'") == [("draft",)]
    assert rows(db, "SELECT count(*) FROM documents")[0][0] == 2  # the replaced one is kept


def test_changed_protected_text_or_policy_version_replaces_the_generation(db):
    """A re-ran: same original bytes (same content_hash), other protected text or policy."""

    def version(text, hours, **policy):
        record = a_record([[H(1, "Leave"), P(text)]])
        provenance = record.provenance.model_copy(
            update={"ingested_at": record.provenance.ingested_at + timedelta(hours=hours), **policy}
        )
        return record.model_copy(update={"provenance": provenance})

    manifest = default_manifest()
    first = put(db, version("Employees get twenty days of leave.", 0), manifest)
    redacted = version("Employees get [REDACTED] days of leave.", 1)
    second = put(db, redacted, manifest)
    assert second.status == "replaced" and second.previous_generation_id == first.generation_id
    third = put(db, version("Employees get [REDACTED] days of leave.", 2,
                            redaction_policy_version="redact-v2"), manifest)  # fmt: skip
    assert third.status == "replaced" and third.previous_generation_id == second.generation_id
    assert rows(db, "SELECT original_content_hash, count(*) FROM documents GROUP BY 1") == [
        (redacted.content_hash, 3)
    ]  # A's hash is the same for all three; it never decided anything
    assert rows(db, "SELECT count(*) FROM chunks WHERE status = 'ACTIVE'")[0][0] == 1
    assert rows(db, "SELECT text FROM chunks WHERE status = 'ACTIVE'")[0][0].count("REDACTED")


def test_same_document_id_in_two_tenants_is_two_documents(served):
    db = served
    a, ma = acl_record(("all-employees",), tenant=ACME)
    b, mb = acl_record(("all-employees",), tenant=OTHER)
    ra, rb = put(db, a, ma), put(db, b, mb)
    assert (ra.status, rb.status) == ("activated", "activated")
    assert ra.generation_id != rb.generation_id

    assert rows(db, "SELECT tenant_id, state, is_latest FROM documents ORDER BY 1") == [
        (ACME, "ACTIVE", True),
        (OTHER, "ACTIVE", True),
    ]
    ids_a = {r[0] for r in rows(db, "SELECT chunk_id FROM chunks WHERE tenant_id = %s", ACME)}
    ids_b = {r[0] for r in rows(db, "SELECT chunk_id FROM chunks WHERE tenant_id = %s", OTHER)}
    assert ids_a and ids_b and not ids_a & ids_b
    for tenant in (ACME, OTHER):
        seen = hits(ctx("group:all-employees", tenant=tenant), "annual leave employees")
        assert seen and {h.chunk.chunk_id for h in seen} <= (ids_a if tenant == ACME else ids_b)
        assert {h.chunk.tenant_id for h in seen} == {tenant}

    # an admin call that does not name the tenant is refused, not guessed
    with connect(db) as conn:
        with pytest.raises(BException) as exc:
            delete(conn, "DOC001")
        assert exc.value.error_code == ErrorCode.B_INPUT_INVALID
        assert delete(conn, "DOC001", tenant_id=OTHER) == ["v1"]
    assert hits(ctx("group:all-employees", tenant=ACME), "annual leave employees")
    assert hits(ctx("group:all-employees", tenant=OTHER), "annual leave employees") == []


def test_an_older_retry_after_a_newer_generation_is_stale(db):
    old, m_old = acl_record(("hr", "engineering"), hours=0)
    newer, m_new = acl_record(("hr", "engineering"), hours=2)
    m_new = m_new.model_copy(update={"access_control": ["group:hr"]})
    active = put(db, newer, m_new)
    before = snapshot(db)

    with pytest.raises(BException) as exc:
        put(db, old, m_old)  # A's older run, retried later
    assert exc.value.error_code == ErrorCode.B_STALE_GENERATION and not exc.value.error.retryable

    result = put(db, old, m_old, raise_errors=False)
    assert result.status == "rejected" and result.state is None
    assert result.error.error_code == ErrorCode.B_STALE_GENERATION
    assert snapshot(db) == before  # nothing written, not even a failure row
    assert rows(db, "SELECT generation_id, state FROM documents") == [
        (active.generation_id, "ACTIVE")
    ]


def test_staged_generation_older_than_the_live_one_is_not_activated(db):
    """Even a stale STAGING row (a crashed retry) cannot take over from a newer generation."""
    old, m_old = acl_record(("hr", "engineering"), hours=0)
    newer, m_new = acl_record(("hr", "engineering"), hours=2)
    live = put(db, newer, m_new.model_copy(update={"access_control": ["group:hr"]}))
    with pytest.raises(BException) as exc:
        put(db, old, m_old)
    assert exc.value.error_code == ErrorCode.B_STALE_GENERATION
    assert rows(db, "SELECT generation_id FROM documents WHERE state = 'ACTIVE'") == [
        (live.generation_id,)
    ]


def test_crash_after_staging_then_retry_with_a_new_acl_never_activates_the_old_staging(
    served, monkeypatch
):
    db = served
    record, manifest = acl_record(("hr", "engineering"))
    real_activate = lifecycle_module.activate

    def crash(*_a, **_k):
        raise RuntimeError("process died after staging")

    monkeypatch.setattr(lifecycle_module, "activate", crash)
    with pytest.raises(RuntimeError):
        put(db, record, manifest)
    stale = rows(db, "SELECT generation_id, state, acl_digest FROM documents")
    assert [r[1] for r in stale] == ["STAGING"]  # staged with the OLD permissions
    assert rows(db, "SELECT DISTINCT status FROM chunks") == [("STAGING",)]
    assert hits(ctx("group:engineering")) == []  # staging is never searchable

    monkeypatch.setattr(lifecycle_module, "activate", real_activate)
    newer, narrowed = acl_record(("hr", "engineering"), hours=1)
    narrowed = narrowed.model_copy(update={"access_control": ["group:hr"]})
    result = put(db, newer, narrowed)

    assert result.status == "activated"  # nothing live before: a first activation
    assert result.generation_id != stale[0][0]
    assert rows(db, "SELECT generation_id, state FROM documents") == [
        (result.generation_id, "ACTIVE")
    ]  # the old staging row is gone
    assert hits(ctx("group:engineering")) == []
    assert hits(ctx("group:hr"))


def test_activate_discards_a_staging_generation_with_a_different_acl(db):
    record, manifest = acl_record(("hr", "engineering"))
    doc = enrich(record, manifest)
    parents, children = chunk(doc)
    embedded = embed_chunks(children, model=FakeModel(), cache=InMemoryEmbeddingCache())
    with connect(db) as conn:
        write_staging(conn, doc, parents, embedded)  # crash right here
    intended = enrich(*acl_record(("hr",), hours=1)).generation.acl_digest
    assert intended != doc.generation.acl_digest

    with connect(db) as conn:
        with pytest.raises(BException) as exc:
            activate(conn, "DOC001", "v1", tenant_id=ACME, expected_acl_digest=intended)
    assert exc.value.error_code == ErrorCode.B_STALE_GENERATION
    assert rows(db, "SELECT count(*) FROM documents")[0][0] == 0
    assert rows(db, "SELECT count(*) FROM chunks")[0][0] == 0


def test_a_replaced_generation_can_be_restored_by_a_newer_input(db):
    """Widening the ACL back is a new ingestion: it recreates the old generation, same ids."""
    r1, m1 = acl_record(("hr", "engineering"), hours=0)
    first = put(db, r1, m1)
    ids_first = {r[0] for r in rows(db, "SELECT chunk_id FROM chunks")}
    r2, m2 = acl_record(("hr", "engineering"), hours=1)
    second = put(db, r2, m2.model_copy(update={"access_control": ["group:hr"]}))
    r3, m3 = acl_record(("hr", "engineering"), hours=2)
    third = put(db, r3, m3)

    assert [first.status, second.status, third.status] == ["activated", "replaced", "replaced"]
    assert third.generation_id == first.generation_id
    assert third.previous_generation_id == second.generation_id
    active = rows(db, "SELECT chunk_id FROM chunks WHERE status = 'ACTIVE'")
    assert {r[0] for r in active} == ids_first


def test_a_generation_deleted_on_purpose_is_not_resurrected_by_the_same_input(db):
    record, manifest = acl_record()
    first = put(db, record, manifest)
    with connect(db) as conn:
        delete(conn, "DOC001", "v1", tenant_id=ACME)
    again = put(db, record, manifest)
    assert again.status == "duplicate" and again.state == S.DELETED
    assert again.generation_id == first.generation_id
    assert rows(db, "SELECT count(*) FROM chunks WHERE status = 'ACTIVE'")[0][0] == 0


# --- 3. identity -------------------------------------------------------------------------


def test_chunk_ids_are_identical_for_identical_generations_and_differ_otherwise():
    record, manifest = acl_record(("hr", "engineering"))
    same_a, same_b = enrich(record, manifest), enrich(record, manifest)
    assert same_a.generation == same_b.generation
    ids = lambda d: [c.chunk_id for c in chunk(d)[1]]  # noqa: E731
    pids = lambda d: [p.parent_id for p in chunk(d)[0]]  # noqa: E731
    assert ids(same_a) == ids(same_b) and pids(same_a) == pids(same_b)

    narrowed = enrich(record, manifest.model_copy(update={"access_control": ["group:hr"]}))
    other_tenant = enrich(*acl_record(("hr", "engineering"), tenant=OTHER))
    draft = enrich(record, manifest.model_copy(update={"trust_level": "draft"}))
    for variant in (narrowed, other_tenant, draft):
        assert variant.generation.generation_id != same_a.generation.generation_id
        assert not set(ids(variant)) & set(ids(same_a))
        assert not set(pids(variant)) & set(pids(same_a))


def test_generation_fields_follow_the_spec():
    record, manifest = acl_record(("hr", "engineering"))
    doc = enrich(record, manifest, embedding_version="model@rev|norm=l2|prefix=x")
    g = doc.generation
    assert g.original_content_hash == record.content_hash  # A's hash, kept as it came
    assert g.representation_id is None  # A sends no descriptor yet: never invented
    assert g.embedding_version == "model@rev|norm=l2|prefix=x"
    assert g.chunker_version == "chunker-1.1.0"
    assert g.source_ingested_at == record.provenance.ingested_at
    assert len({g.protected_digest, g.acl_digest, g.policy_digest, g.generation_id}) == 4

    # the embedding version and the representation id are part of the identity
    other_model = enrich(record, manifest, embedding_version="other@rev|norm=l2|prefix=x")
    with_repr = enrich(record, manifest, representation_id="REP-1")
    assert other_model.generation.generation_id != g.generation_id
    assert with_repr.generation.representation_id == "REP-1"
    assert with_repr.generation.generation_id != g.generation_id
    # A's original-bytes hash alone is not part of it
    rehash = record.model_copy(update={"content_hash": "sha256:" + "9" * 64})
    same_identity = enrich(rehash, manifest, embedding_version=g.embedding_version)
    assert same_identity.generation.generation_id == g.generation_id
    # ACL order does not matter
    swapped, ms = acl_record(("engineering", "hr"))
    assert enrich(swapped, ms).generation.acl_digest == g.acl_digest


def test_documents_table_keeps_the_generation_columns(db):
    record, manifest = acl_record()
    result = put(db, record, manifest)
    (row,) = rows(
        db,
        "SELECT tenant_id, generation_id, original_content_hash, protected_digest, acl_digest, "
        "policy_digest, embedding_version, representation_id, source_ingested_at FROM documents",
    )
    assert row[0] == ACME and row[1] == result.generation_id
    assert row[2] == record.content_hash and all(row[3:7]) and row[7] is None
    assert row[8] == record.provenance.ingested_at
    # tenant is part of the keys: the same chunk row cannot exist without its document generation
    with psycopg.connect(db) as conn:
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            conn.execute(
                "UPDATE chunks SET tenant_id = 'TENANT_X' WHERE chunk_id = "
                "(SELECT chunk_id FROM chunks LIMIT 1)"
            )


# --- 4. IngestResult cases for failures -----------------------------------------------------


def test_failures_come_back_as_results_when_errors_are_not_raised(db):
    record, manifest = acl_record()
    bad = put(db, record, manifest, model=FakeModel(fail_times=99), raise_errors=False,
              embedder_config=__import__("component_b.embedder", fromlist=["x"]).EmbedderConfig(
                  max_attempts=1, backoff_seconds=0))  # fmt: skip
    assert bad.status == "rejected" and bad.state == S.EMBED_FAILED
    assert bad.error.error_code == ErrorCode.B_EMBED_FAILED and bad.generation_id
    assert rows(db, "SELECT state, generation_id FROM documents") == [
        ("EMBED_FAILED", bad.generation_id)
    ]
    ok = put(db, record, manifest)  # the retry replaces the failed row
    assert ok.status == "activated" and ok.generation_id == bad.generation_id
    assert rows(db, "SELECT state FROM documents") == [("ACTIVE",)]


def test_a_failed_replacement_leaves_the_live_generation_serving(served, monkeypatch):
    db = served
    record, manifest = acl_record()
    live = put(db, record, manifest)
    newer, narrowed = acl_record(hours=1)
    narrowed = narrowed.model_copy(update={"access_control": ["group:hr"]})
    from component_b.embedder import EmbedderConfig

    result = put(
        db, newer, narrowed, model=FakeModel(fail_times=99), raise_errors=False,
        embedder_config=EmbedderConfig(max_attempts=1, backoff_seconds=0),
    )  # fmt: skip
    assert result.status == "rejected"
    states = dict(rows(db, "SELECT generation_id, state FROM documents"))
    assert states[live.generation_id] == "ACTIVE" and result.generation_id in states
    assert states[result.generation_id] == "EMBED_FAILED"
    assert hits(ctx("group:hr", "group:engineering"))


def test_a_retry_with_the_same_timestamp_never_restores_a_replaced_generation(served):
    """A manifest-only change keeps A's ingested_at, so a queued retry of the earlier job is not
    "older". It must still not bring the wider ACL back, not even after a delete."""
    db = served
    record, wide = acl_record(("hr", "engineering"))
    narrow = wide.model_copy(update={"access_control": ["group:hr"]})
    put(db, record, wide)
    live = put(db, record, narrow)
    assert live.status == "replaced"
    before = snapshot(db)

    with pytest.raises(BException) as exc:
        put(db, record, wide)
    assert exc.value.error_code == ErrorCode.B_STALE_GENERATION
    assert snapshot(db) == before
    assert hits(ctx("group:engineering")) == [] and hits(ctx("group:hr"))

    with connect(db) as conn:
        delete(conn, "DOC001", "v1", tenant_id=ACME)
    with pytest.raises(BException) as exc:
        put(db, record, wide)
    assert exc.value.error_code == ErrorCode.B_STALE_GENERATION
    assert hits(ctx("group:hr", "group:engineering")) == []


def test_an_older_input_does_not_discard_a_newer_staging_generation(db):
    """Two runs overlap: the newer one has staged but not activated yet."""
    old, m_old = acl_record(("hr", "engineering"), hours=0)
    newer = enrich(*acl_record(("hr",), hours=2))
    parents, children = chunk(newer)
    embedded = embed_chunks(children, model=FakeModel(), cache=InMemoryEmbeddingCache())
    with connect(db) as conn:
        write_staging(conn, newer, parents, embedded)
    with pytest.raises(BException) as exc:
        put(db, old, m_old)
    assert exc.value.error_code == ErrorCode.B_STALE_GENERATION
    assert rows(db, "SELECT generation_id, state FROM documents") == [
        (newer.generation.generation_id, "STAGING")
    ]
