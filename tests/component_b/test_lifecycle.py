"""M5 lifecycle tests against real Postgres (testcontainers)."""

import threading
from datetime import date

import psycopg
import pytest

from component_b.chunker import chunk
from component_b.contracts import DocumentState, ErrorCode
from component_b.embedder import InMemoryEmbeddingCache, embed_chunks
from component_b.errors import BException
from component_b.lifecycle import (
    ALLOWED,
    FLAG_OLDER_THAN_ACTIVE,
    activate,
    can_transition,
    check_transition,
    delete,
    purge_deleted,
    reconcile,
    update_acl,
)
from component_b.store import connect, ingest, write_staging
from tests.component_b.helpers import FakeModel, enriched_fixture, load_fixture

S = DocumentState


def run_ingest(dsn, name="handbook_pdf", manifest_update=None):
    record, manifest = load_fixture(name)
    if manifest_update:
        manifest = manifest.model_copy(update=manifest_update)
    return ingest(record, manifest, dsn, model=FakeModel(), cache=InMemoryEmbeddingCache())


def versions(dsn):
    with psycopg.connect(dsn) as conn:
        return conn.execute(
            "SELECT d.document_version, d.state, d.is_latest, "
            "count(c.chunk_id), count(*) FILTER (WHERE c.status = d.state), "
            "count(*) FILTER (WHERE c.is_latest) "
            "FROM documents d LEFT JOIN chunks c USING (document_id, document_version) "
            "GROUP BY 1, 2, 3 ORDER BY 1"
        ).fetchall()


# --- state machine -------------------------------------------------------------------------


def test_every_state_has_a_row_and_the_table_matches_the_documented_flow():
    assert set(ALLOWED) == set(S)
    for a, b in [
        (S.RECEIVED, S.ENRICHED), (S.ENRICHED, S.CHUNKED), (S.CHUNKED, S.EMBEDDED),
        (S.EMBEDDED, S.STAGING), (S.STAGING, S.ACTIVE), (S.ACTIVE, S.SUPERSEDED),
        (S.ACTIVE, S.DELETED), (S.RECEIVED, S.QUARANTINED), (S.CHUNKED, S.EMBED_FAILED),
        (S.EMBEDDED, S.INDEX_FAILED),
    ]:  # fmt: skip
        assert can_transition(a, b), (a, b)
    assert ALLOWED[S.DELETED] == frozenset()


@pytest.mark.parametrize(
    ("src", "dst"),
    [(S.DELETED, S.ACTIVE), (S.SUPERSEDED, S.STAGING), (S.ACTIVE, S.STAGING),
     (S.RECEIVED, S.ACTIVE), (S.QUARANTINED, S.ACTIVE), (S.EMBED_FAILED, S.ACTIVE)],
)  # fmt: skip
def test_invalid_transition_raises(src, dst):
    with pytest.raises(BException) as exc:
        check_transition(src, dst)
    assert exc.value.error_code == ErrorCode.B_INVALID_TRANSITION


def test_deleted_version_cannot_be_activated(db):
    run_ingest(db)
    with connect(db) as conn:
        delete(conn, "DOC001", "v1")
        with pytest.raises(BException) as exc:
            activate(conn, "DOC001", "v1")
    assert exc.value.error_code == ErrorCode.B_INVALID_TRANSITION


# --- activate ------------------------------------------------------------------------------


def test_v2_becomes_active_and_latest_and_v1_is_superseded(db, capsys):
    run_ingest(db, "handbook_pdf")
    assert [(v, s, latest) for v, s, latest, *_ in versions(db)] == [("v1", "ACTIVE", True)]
    result = run_ingest(db, "handbook_pdf_v2")
    assert result.state == S.ACTIVE and result.is_latest and result.superseded_version == "v1"

    rows = versions(db)
    with capsys.disabled():
        print("\nversion  state       is_latest  chunks  chunks_with_same_status  chunks_latest")
        for v, s, latest, n, same, n_latest in rows:
            print(f"{v:<8} {s:<11} {latest!s:<10} {n:<7} {same:<24} {n_latest}")
    (v1, v2) = rows
    assert v1[:3] == ("v1", "SUPERSEDED", False) and v1[3] == v1[4] and v1[5] == 0
    assert v2[:3] == ("v2", "ACTIVE", True) and v2[3] == v2[4] == v2[5] > 0


def test_older_effective_date_is_stored_but_not_latest_and_flagged(db):
    run_ingest(db, "handbook_pdf", {"effective_date": date(2026, 6, 1)})
    result = run_ingest(db, "handbook_pdf_v2", {"effective_date": date(2026, 1, 1)})
    assert result.state == S.SUPERSEDED and result.is_latest is False
    assert FLAG_OLDER_THAN_ACTIVE in result.flags
    assert [(v, s, latest) for v, s, latest, *_ in versions(db)] == [
        ("v1", "ACTIVE", True),
        ("v2", "SUPERSEDED", False),
    ]
    assert reconcile_ok(db)


def test_activate_is_idempotent_and_rejects_unknown_versions(db):
    run_ingest(db)
    with connect(db) as conn:
        assert activate(conn, "DOC001", "v1").state == S.ACTIVE
        with pytest.raises(BException):
            activate(conn, "DOC001", "v9")


def test_post_write_check_blocks_activation_and_stores_index_failed(db):
    doc = enriched_fixture("handbook_pdf")
    parents, children = chunk(doc)
    embedded = embed_chunks(children, model=FakeModel(), cache=InMemoryEmbeddingCache())
    with connect(db) as conn:
        write_staging(conn, doc, parents, embedded)
        conn.execute("DELETE FROM chunks WHERE chunk_id = %s", (embedded[0].chunk_id,))
        conn.commit()
        with pytest.raises(BException) as exc:
            activate(conn, "DOC001", "v1")
    assert exc.value.error_code == ErrorCode.B_INDEX_WRITE_FAILED and exc.value.error.retryable
    # the failure is a stored state now (error_code, timestamp), not a version stuck in STAGING
    assert versions(db)[0][1] == "INDEX_FAILED"
    with psycopg.connect(db) as conn:
        assert conn.execute(
            "SELECT error_code, failed_at IS NOT NULL FROM documents"
        ).fetchone() == (
            "B_INDEX_WRITE_FAILED",
            True,
        )


def test_ingest_finishes_a_version_stuck_in_staging(db):
    doc = enriched_fixture("handbook_pdf")
    parents, children = chunk(doc)
    embedded = embed_chunks(children, model=FakeModel(), cache=InMemoryEmbeddingCache())
    with connect(db) as conn:
        write_staging(conn, doc, parents, embedded)
    model = FakeModel()
    record, manifest = load_fixture("handbook_pdf")
    result = ingest(record, manifest, db, model=model, cache=InMemoryEmbeddingCache())
    assert result.state == S.ACTIVE and model.calls == []


def test_latest_is_never_zero_or_two_while_a_new_version_activates(db):
    run_ingest(db, "handbook_pdf")
    # stage v2 without activating, so only the swap happens while the reader runs
    doc = enriched_fixture("handbook_pdf_v2")
    parents, children = chunk(doc)
    embedded = embed_chunks(children, model=FakeModel(), cache=InMemoryEmbeddingCache())
    with connect(db) as conn:
        write_staging(conn, doc, parents, embedded)

    stop, bad, samples = threading.Event(), [], [0]

    def reader():
        with psycopg.connect(db, autocommit=True) as rc:
            while not stop.is_set():
                docs = rc.execute(
                    "SELECT document_id, count(*) FROM documents WHERE is_latest "
                    "GROUP BY document_id UNION ALL SELECT 'none', 0 WHERE NOT EXISTS "
                    "(SELECT 1 FROM documents WHERE is_latest)"
                ).fetchall()
                chunk_versions = rc.execute(
                    "SELECT count(DISTINCT document_version) FROM chunks "
                    "WHERE status = 'ACTIVE' AND is_latest"
                ).fetchone()[0]
                samples[0] += 1
                if docs != [("DOC001", 1)] or chunk_versions != 1:
                    bad.append((docs, chunk_versions))

    t = threading.Thread(target=reader)
    t.start()
    try:
        while samples[0] < 20:
            pass
        with connect(db) as conn:
            result = activate(conn, "DOC001", "v2")
        after = samples[0]
        while samples[0] < after + 20:
            pass
    finally:
        stop.set()
        t.join()
    assert result.state == S.ACTIVE
    assert samples[0] >= 40
    assert bad == []


def test_two_latest_versions_are_impossible_even_by_hand(db):
    run_ingest(db, "handbook_pdf")
    run_ingest(db, "handbook_pdf_v2")
    with psycopg.connect(db) as conn, pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute("UPDATE documents SET is_latest = true WHERE document_version = 'v1'")


# --- delete / purge ------------------------------------------------------------------------


def test_delete_leaves_no_active_chunk(db):
    run_ingest(db, "handbook_pdf")
    run_ingest(db, "handbook_pdf_v2")
    with connect(db) as conn:
        assert delete(conn, "DOC001") == ["v1", "v2"]
        assert delete(conn, "DOC001") == []  # already deleted: nothing to do
    with psycopg.connect(db) as conn:
        statuses = {r[0] for r in conn.execute("SELECT DISTINCT status FROM chunks")}
        latest = conn.execute("SELECT count(*) FROM chunks WHERE is_latest").fetchone()[0]
        states = {r[0] for r in conn.execute("SELECT DISTINCT state FROM documents")}
    assert statuses == {"DELETED"} and latest == 0 and states == {"DELETED"}


def test_delete_one_version_keeps_the_other(db):
    run_ingest(db, "handbook_pdf")
    run_ingest(db, "handbook_pdf_v2")
    with connect(db) as conn:
        assert delete(conn, "DOC001", "v1") == ["v1"]
        with pytest.raises(BException):
            delete(conn, "NOPE")
    assert [(v, s) for v, s, *_ in versions(db)] == [("v1", "DELETED"), ("v2", "ACTIVE")]


def test_purge_removes_only_old_deleted_rows(db):
    run_ingest(db, "handbook_pdf")
    run_ingest(db, "handbook_pdf_v2")
    with connect(db) as conn:
        delete(conn, "DOC001", "v1")
        assert purge_deleted(conn, 30) == []  # deleted just now: inside the retention period
        conn.execute("UPDATE documents SET deleted_at = now() - interval '31 days'")
        conn.commit()
        assert purge_deleted(conn, 30) == [("DOC001", "v1")]
    with psycopg.connect(db) as conn:
        left = conn.execute("SELECT DISTINCT document_version FROM chunks").fetchall()
        parents = conn.execute("SELECT DISTINCT document_version FROM parent_chunks").fetchall()
    assert left == [("v2",)] and parents == [("v2",)]  # cascade removed v1's parents and chunks


# --- ACL -----------------------------------------------------------------------------------


def test_update_acl_changes_every_chunk_and_bumps_acl_version(db):
    run_ingest(db, "handbook_pdf")
    run_ingest(db, "handbook_pdf_v2")
    with connect(db) as conn:
        assert update_acl(conn, "DOC001", ["group:hr", "group:hr", "group:legal"]) == 2
    with psycopg.connect(db) as conn:
        chunks = conn.execute(
            "SELECT access_control, acl_version, metadata->'access_control', "
            "(metadata->>'acl_version')::int FROM chunks"
        ).fetchall()
        docs = conn.execute("SELECT access_control, acl_version FROM documents").fetchall()
    assert chunks and docs
    assert {(tuple(a), v, tuple(m), mv) for a, v, m, mv in chunks} == {
        (("group:hr", "group:legal"), 2, ("group:hr", "group:legal"), 2)
    }
    assert {(tuple(a), v) for a, v in docs} == {(("group:hr", "group:legal"), 2)}
    assert reconcile_ok(db)


@pytest.mark.parametrize("bad", [[], [""], ["  "]])
def test_update_acl_rejects_empty(db, bad):
    run_ingest(db)
    with connect(db) as conn:
        with pytest.raises(BException) as exc:
            update_acl(conn, "DOC001", bad)
    assert exc.value.error_code == ErrorCode.B_ACL_MISSING
    with psycopg.connect(db) as conn:
        assert conn.execute("SELECT acl_version FROM documents").fetchone()[0] == 1


# --- reconcile -----------------------------------------------------------------------------


def reconcile_ok(dsn) -> bool:
    with connect(dsn) as conn:
        return reconcile(conn) == []


def test_reconcile_is_clean_after_normal_ingests(db):
    assert reconcile_ok(db)
    run_ingest(db, "handbook_pdf")
    run_ingest(db, "handbook_pdf_v2")
    assert reconcile_ok(db)


def test_reconcile_finds_damage(db):
    run_ingest(db, "handbook_pdf")
    with psycopg.connect(db, autocommit=True) as conn:
        ids = [r[0] for r in conn.execute("SELECT chunk_id FROM chunks ORDER BY ordinal")]
        conn.execute("DELETE FROM chunks WHERE chunk_id = %s", (ids[0],))
        conn.execute("UPDATE chunks SET status = 'STAGING' WHERE chunk_id = %s", (ids[1],))
        conn.execute(
            "UPDATE chunks SET access_control = '{group:x}' WHERE chunk_id = %s", (ids[2],)
        )
    with connect(db) as conn:
        kinds = {m.kind for m in reconcile(conn)}
    assert {"chunk_count", "chunk_status", "acl_drift"} <= kinds
