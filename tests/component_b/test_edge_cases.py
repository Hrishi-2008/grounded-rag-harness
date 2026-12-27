"""One fixture and test per row of the edge-case table (docs/component_b.md section 14).
Rows that are not reproducible with A's output are listed in section 22 of the docs."""

import logging
import threading
import time
from collections import Counter
from datetime import date

import psycopg
import pytest

from component_b import facade
from component_b.chunker import chunk
from component_b.config import AdapterConfig
from component_b.contracts import DocumentState, ErrorCode, SearchContext
from component_b.embedder import InMemoryEmbeddingCache
from component_b.errors import BException
from component_b.lifecycle import FLAG_OLDER_THAN_ACTIVE, reconcile
from component_b.metadata import enrich
from component_b.store import connect, ingest
from tests.component_b.helpers import (
    TBL,
    FakeModel,
    a_record,
    default_manifest,
    enriched_fixture,
    load_fixture,
)

DISCLAIMER = "This document is confidential and may not be shared outside the company."


def ctx(*principals, tenant="TENANT_ACME"):
    return SearchContext(
        tenant_id=tenant,
        principals=list(principals) or ["group:all-employees"],
        request_id="req-edge",
        deadline_ms=10_000,
    )


def put(dsn, name, *, manifest=None, adapter_config=None):
    record, base = load_fixture(name)
    kwargs = {"adapter_config": adapter_config} if adapter_config else {}
    return ingest(
        record, manifest or base, dsn, model=FakeModel(), cache=InMemoryEmbeddingCache(), **kwargs
    )


# --- chunking edge cases (no database) -----------------------------------------------------


def test_no_headings_one_synthetic_parent_per_page_children_by_paragraph():
    parents, children = chunk(enriched_fixture("edge_no_headings"))
    assert [p.section_path for p in parents] == [["Page 1"], ["Page 2"]]
    assert [(p.page_start, p.page_end) for p in parents] == [(1, 1), (2, 2)]
    assert {c.parent_id for c in children} == {p.parent_id for p in parents}
    assert all(c.page_start == c.page_end for c in children)


def test_one_sentence_longer_than_the_max_is_split_into_windows_with_overlap():
    doc = enriched_fixture("edge_long_sentence")
    _, children = chunk(doc)
    assert len(children) >= 4
    assert {c.split_reason for c in children} == {"long_sentence"}
    assert all(c.token_count <= 400 for c in children)
    # consecutive windows overlap: the tail of one reappears at the head of the next
    for a, b in zip(children, children[1:], strict=False):
        assert set(a.text.split()[-30:]) & set(b.text.split()[:30])


def test_sections_under_40_tokens_merge_into_the_next_sibling_and_keep_both_titles():
    parents, children = chunk(enriched_fixture("edge_tiny_sections"))
    assert len(parents) == 1 and len(children) == 1
    header = children[0].context_header
    assert "Badges + Visitors + Parking" in header
    for words in ("badge", "Visitors sign in", "Alpha"):
        assert words.lower() in children[0].text.lower() or words in children[0].text


def test_table_across_two_pages_is_one_table_with_a_page_range_and_rows_never_split():
    doc = enriched_fixture("edge_table_two_pages")
    assert len(doc.tables) == 1
    table = doc.tables[0]
    assert (table.page_number, table.page_end, len(table.rows)) == (1, 2, 25)
    assert table.table_ids == ["t1", "t2"]

    _, children = chunk(doc)
    groups = [c for c in children if c.chunk_type.value == "table"]
    assert [(c.page_start, c.page_end) for c in groups] == [(1, 1), (1, 2), (2, 2)]
    rows_seen = []
    for c in groups:
        lines = c.text.split("\n")
        assert lines[0] == "Ticket | Owner | Status"  # header repeated in every group
        rows_seen += lines[1:]
    assert rows_seen == [
        f"T{i:03d} | owner{i % 4} | {['open', 'done'][i % 2]}" for i in range(1, 26)
    ]
    for c in groups:  # both A table blocks are traceable from the chunk
        assert {"p1-b3", "p2-b1"} == set(c.metadata.source_block_ids)


def test_tables_that_are_not_a_continuation_stay_separate():
    hdr = ["a", "b"]
    rows = [["1", "2"]]
    kinds = {
        "different header": ([TBL("t1", hdr, rows)], [TBL("t2", ["a", "c"], rows)]),
        "paragraph between": (
            [TBL("t1", hdr, rows)],
            [("paragraph", "text"), TBL("t2", hdr, rows)],
        ),
        "caption on second": ([TBL("t1", hdr, rows)], [TBL("t2", hdr, rows, "Table 2")]),
        "not last on page": (
            [TBL("t1", hdr, rows), ("paragraph", "after")],
            [TBL("t2", hdr, rows)],
        ),
    }
    for label, (p1, p2) in kinds.items():
        doc = enrich(a_record([p1, p2]), default_manifest())
        assert len(doc.tables) == 2, label


def test_section_running_over_a_page_break_keeps_the_page_range_on_its_parent():
    doc = enriched_fixture("edge_page_break")
    parents, children = chunk(doc)
    assert [(p.page_start, p.page_end) for p in parents] == [(1, 2)]  # "pp. 1 to 2"
    # children are cut at the page break (docs 18.9), each stores its own page
    assert [(c.page_start, c.page_end) for c in children] == [(1, 1), (2, 2)]
    for c in children:
        page = doc.pages[c.page_start - 1]
        assert page.text[c.char_start : c.char_end] == c.text


def test_repeated_disclaimer_is_indexed_once_per_section_path():
    _, children = chunk(enriched_fixture("edge_repeated_disclaimer"))
    keys = Counter((tuple(c.section_path), c.text_hash) for c in children)
    assert max(keys.values()) == 1  # no exact duplicate inside one section
    alone = [c for c in children if c.text == DISCLAIMER]
    assert len(alone) == 1  # the two identical footer pages became one chunk
    assert alone[0].section_path == ["Handbook", "Expenses"]
    # the same sentence in a different section is kept (it may be the answer there)
    paths_with_text = {tuple(c.section_path) for c in children if DISCLAIMER in c.text}
    assert paths_with_text == {("Handbook", "Leave"), ("Handbook", "Expenses")}


def test_csv_with_thousands_of_rows_is_row_groups_with_the_header():
    rows = [[f"R{i}", str(i)] for i in range(3000)]
    doc = enrich(a_record([[TBL("t1", ["id", "n"], rows)]], source_type="csv"), default_manifest())
    _, children = chunk(doc)
    assert len(children) == 300
    assert all(c.text.startswith("id | n\n") and c.chunk_type.value == "table" for c in children)
    assert all(len(c.text.split("\n")) == 11 for c in children)


def test_non_english_documents_are_indexed_but_flagged():
    record = a_record([[("paragraph", "यह एक नीति है।")]], language="hi")
    doc = enrich(record, default_manifest())
    assert "language_not_english:hi" in doc.flags
    assert "language_not_english" not in " ".join(
        enrich(a_record([[("paragraph", "text")]], language="en-GB"), default_manifest()).flags
    )


# --- ACL with an unknown group ----------------------------------------------------------------


def test_unknown_acl_group_is_accepted_flagged_and_logged(caplog):
    record, manifest = load_fixture("edge_unknown_group")
    known = AdapterConfig(known_groups=frozenset({"group:all-employees"}))
    caplog.set_level(logging.WARNING, logger="component_b.metadata")
    doc = enrich(record, manifest, known)
    assert doc.access_control == ["group:all-employees", "group:project-phoenix"]
    assert [f for f in doc.flags if f.startswith("acl_")] == [
        "acl_unknown_group:group:project-phoenix"
    ]
    assert any("project-phoenix" in r.getMessage() for r in caplog.records)
    # without a list of known groups nothing is flagged
    assert not [f for f in enrich(record, manifest).flags if f.startswith("acl_")]


def test_document_with_an_unknown_group_is_searchable_by_that_group(db):
    facade.configure(db)
    try:
        known = AdapterConfig(known_groups=frozenset({"group:all-employees"}))
        put(db, "edge_unknown_group", adapter_config=known)
        phoenix = facade.keyword_search(
            ctx("group:project-phoenix", tenant="acme"), "alpha delta", k=5
        )
        assert phoenix.returned > 0
        # a member of only some other group sees nothing
        assert (
            facade.keyword_search(ctx("group:sales", tenant="acme"), "alpha delta", k=5).returned
            == 0
        )
    finally:
        facade.configure(None)


# --- versions and concurrency ------------------------------------------------------------------


def test_new_version_with_an_older_effective_date_is_stored_but_not_latest(db):
    facade.configure(db)
    try:
        put(db, "handbook_pdf")
        record, _ = load_fixture("handbook_pdf_v2")
        older = load_fixture("handbook_pdf_v2")[1].model_copy(
            update={"effective_date": date(2025, 6, 1)}
        )
        result = put_record(db, record, older)
        assert result.state == DocumentState.SUPERSEDED and result.is_latest is False
        assert FLAG_OLDER_THAN_ACTIVE in result.flags  # flagged for admin review
        with psycopg.connect(db) as conn:
            rows = conn.execute(
                "SELECT document_version, state, is_latest FROM documents ORDER BY 1"
            ).fetchall()
        assert rows == [("v1", "ACTIVE", True), ("v2", "SUPERSEDED", False)]
        found = facade.keyword_search(ctx(), "paid leave", k=10)
        assert {r.chunk.document_version for r in found.results} == {"v1"}
        with connect(db) as conn:
            assert reconcile(conn) == []
    finally:
        facade.configure(None)


def put_record(dsn, record, manifest):
    return ingest(record, manifest, dsn, model=FakeModel(), cache=InMemoryEmbeddingCache())


def test_two_versions_uploaded_at_the_same_moment_end_with_one_latest_by_effective_date(db):
    r1, m1 = load_fixture("handbook_pdf")
    r2, m2 = load_fixture("handbook_pdf_v2")  # effective 2026-06-01, newer than v1
    barrier, errors = threading.Barrier(2), []

    def run(record, manifest):
        try:
            barrier.wait()
            put_record(db, record, manifest)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [
        threading.Thread(target=run, args=(r1, m1)),
        threading.Thread(target=run, args=(r2, m2)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    with psycopg.connect(db) as conn:
        rows = conn.execute(
            "SELECT document_version, state, is_latest FROM documents ORDER BY 1"
        ).fetchall()
        latest = conn.execute(
            "SELECT count(DISTINCT document_version) FROM chunks WHERE is_latest"
        ).fetchone()[0]
    # whichever thread got the lock first, v2 (newer effective_date) is the latest version
    assert rows == [("v1", "SUPERSEDED", False), ("v2", "ACTIVE", True)]
    assert latest == 1


# --- search edge cases ---------------------------------------------------------------------------


def test_k_larger_than_the_allowed_chunks_returns_what_exists_never_padding(db):
    facade.configure(db)
    try:
        put(db, "handbook_pdf")
        with psycopg.connect(db) as conn:
            n = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
        vec = facade.embed_query("leave", model=FakeModel())
        for resp in (
            facade.vector_search(ctx(), vec, k=200),
            facade.keyword_search(ctx(), "leave employee benefits days", k=200),
        ):
            assert resp.status == "ok" and 0 < resp.returned <= n < 200
        assert facade.vector_search(ctx(), vec, k=200).returned == n
    finally:
        facade.configure(None)


def test_hnsw_index_not_ready_vector_search_unavailable_keyword_search_works(db):
    facade.configure(db)
    put(db, "handbook_pdf")
    with psycopg.connect(db, autocommit=True) as admin:
        # what Postgres shows for an index that is still being built
        admin.execute(
            "UPDATE pg_index SET indisvalid = false "
            "WHERE indexrelid = 'chunks_embedding_hnsw'::regclass"
        )
    try:
        h = facade.health()
        assert h.status == "degraded" and h.indexes["chunks_embedding_hnsw"] == "invalid"
        with pytest.raises(BException) as exc:
            facade.vector_search(ctx(), facade.embed_query("leave", model=FakeModel()), k=5)
        assert exc.value.error_code == ErrorCode.B_BACKEND_UNAVAILABLE
        assert exc.value.error.retryable
        assert facade.keyword_search(ctx(), "paid leave", k=5).returned > 0  # still works
    finally:
        with psycopg.connect(db, autocommit=True) as admin:
            admin.execute(
                "UPDATE pg_index SET indisvalid = true "
                "WHERE indexrelid = 'chunks_embedding_hnsw'::regclass"
            )
        facade.configure(None)
    time.sleep(0)
    facade.configure(db)
    try:
        assert facade.health().status == "ok"
        assert facade.vector_search(
            ctx(), facade.embed_query("leave", model=FakeModel()), 5
        ).returned
    finally:
        facade.configure(None)
