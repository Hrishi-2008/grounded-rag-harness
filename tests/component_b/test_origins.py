"""ChunkOrigin source maps (docs/component_b.md section 25)."""

import json

import pytest

from component_b import facade
from component_b.a_schema import NormalizedDocument
from component_b.chunker import chunk_with_origins, exact_digest
from component_b.contracts import ChunkOrigin, ErrorCode, IngestionManifest, SearchContext
from component_b.embedder import InMemoryEmbeddingCache
from component_b.errors import BException
from component_b.lifecycle import delete, purge_deleted
from component_b.metadata import enrich
from component_b.store import connect, ingest
from scripts.make_origin_fixtures import OUT_DIR, ambiguous_record, build, render
from tests.component_b.helpers import (
    FIXTURES,
    TBL,
    FakeModel,
    H,
    P,
    a_record,
    default_manifest,
    load_fixture,
    paragraph,
)

REFUSED = {"partial", "failed"}
FIXTURE_NAMES = sorted(
    p.stem
    for p in FIXTURES.glob("*.json")
    if not p.name.endswith(".manifest.json") and p.stem not in REFUSED
)


def mapped(record, manifest=None):
    _, children, origins = chunk_with_origins(enrich(record, manifest or default_manifest()))
    assert [c.chunk_id for c in children] == [o.chunk_id for o in origins]
    return list(zip(children, origins, strict=True))


def check(record, chunk, origin) -> None:
    """Every guarantee of the contract, verified against A's ORIGINAL record only."""
    blocks = {b.block_id: (i, b) for i, p in enumerate(record.pages) for b in p.blocks}
    tables = {t.table_id: t for t in record.tables}
    assert origin.exact_digest == exact_digest(chunk.text)
    assert origin.text_hash == chunk.text_hash
    assert origin.source_block_ids == chunk.metadata.source_block_ids
    pos = 0
    for s in origin.segments:
        assert s.chunk_start == pos < s.chunk_end  # no gap, no overlap, not empty
        pos = s.chunk_end
        piece = chunk.text[s.chunk_start : s.chunk_end]
        if s.kind == "text":
            page = record.pages[s.page_index]
            assert page.text[s.block_start : s.block_end] == piece
            assert s.page_number == page.page_number
            page_index, block = blocks[s.block_id]
            assert page_index == s.page_index and piece in block.text
        elif s.kind == "cell":
            table = tables[s.table_id]
            assert table.rows[s.row_index][s.column_index] == piece
            assert table.headers[s.column_index] == s.column
            assert s.page_number == table.page_number
            assert s.table_id in [b.table_id for b in record.pages[s.page_index].blocks]
        else:
            assert s.role in ("header", "separator")
    assert pos == len(chunk.text)
    if chunk.chunk_type == "table":
        assert chunk.char_start is None and chunk.char_end is None
        assert not [s for s in origin.segments if s.kind == "text"]
    else:
        assert not [s for s in origin.segments if s.kind == "cell"]
        assert (
            record.pages[origin.segments[0].page_index].text[chunk.char_start : chunk.char_end]
            == chunk.text
        )


# --- the contract on A's fixtures -----------------------------------------------------------


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_every_chunk_of_every_fixture_maps_to_its_source(name):
    record, manifest = load_fixture(name)
    try:
        pairs = mapped(record, manifest)
    except BException as exc:  # only a fixture that never gets as far as chunking
        assert exc.error_code == ErrorCode.B_ACL_MISSING
        return
    assert pairs
    for chunk, origin in pairs:
        check(record, chunk, origin)


@pytest.mark.parametrize("name", ["handbook_pdf", "edge_table_two_pages", "leave_csv"])
def test_same_input_gives_identical_origins(name):
    first = [o.model_dump(mode="json") for _, o in mapped(*load_fixture(name))]
    again = [o.model_dump(mode="json") for _, o in mapped(*load_fixture(name))]
    assert first == again


# --- specific shapes ------------------------------------------------------------------------


def test_a_paragraph_split_over_children_maps_both_back():
    record = a_record([[H(1, "Leave"), P(paragraph(0, 80))]])
    pairs = [(c, o) for c, o in mapped(record) if "p1-b2" in o.source_block_ids]
    assert len(pairs) >= 2
    spans = []
    for chunk, origin in pairs:
        check(record, chunk, origin)
        (seg,) = [s for s in origin.segments if s.kind == "text" and s.block_id == "p1-b2"]
        spans.append((seg.block_start, seg.block_end))
    block_start = record.pages[0].text.index(record.pages[0].blocks[1].text)
    assert spans[0][0] == block_start and spans[-1][1] == len(record.pages[0].text)
    assert all(b[0] <= a[1] + 1 and b[0] > a[0] for a, b in zip(spans, spans[1:], strict=False))


def test_offsets_are_code_points():
    record = a_record([[H(1, "Café 🏝️"), P("Employees get 20 days 🏝️ of leave — née.")]])
    for chunk, origin in mapped(record):
        check(record, chunk, origin)


def test_repeated_values_resolve_to_their_own_row_and_column():
    rows = [["10", "10", "10"], ["10", "10", "20"], ["20", "10", "10"]]
    record = a_record([[H(1, "Pay"), TBL("t1", ["A", "B", "C"], rows)]])
    ((chunk, origin),) = mapped(record)
    check(record, chunk, origin)
    cells = [s for s in origin.segments if s.kind == "cell"]
    assert [(s.row_index, s.column) for s in cells] == [(r, c) for r in range(3) for c in "ABC"]
    assert len({(s.chunk_start, s.chunk_end) for s in cells}) == 9


def test_odd_cells_keep_a_s_exact_value():
    """Double spaces, newlines, pipes and empty cells: the value is not rewritten."""
    rows = [["two  spaces", "a | b"], ["line\nbreak", ""]]
    record = a_record([[H(1, "Odd"), TBL("t1", ["Name", "Name"], rows)]])
    ((chunk, origin),) = mapped(record)
    check(record, chunk, origin)
    cells = [s for s in origin.segments if s.kind == "cell"]
    assert [(s.row_index, s.column_index) for s in cells] == [(0, 0), (0, 1), (1, 0)]
    assert [chunk.text[s.chunk_start : s.chunk_end] for s in cells] == [
        "two  spaces",
        "a | b",
        "line\nbreak",
    ]


def test_continued_table_cells_point_to_the_original_table_and_page():
    head = ["Grade", "Days"]
    first = [[f"G{i}", "10"] for i in range(4)]
    second = [[f"G{i}", "10"] for i in range(4, 7)]
    record = a_record(
        [[H(1, "Leave"), TBL("t1", head, first)], [TBL("t2", head, second)]],
    )
    # the continuation keeps the heading path, as A reports it
    ((chunk, origin),) = mapped(record)
    check(record, chunk, origin)
    cells = [s for s in origin.segments if s.kind == "cell"]
    got = {(s.table_id, s.page_number, s.row_index) for s in cells}
    assert got == {("t1", 1, i) for i in range(4)} | {("t2", 2, i) for i in range(3)}
    value = {(s.table_id, s.row_index, s.column): chunk.text[s.chunk_start : s.chunk_end]
             for s in cells}  # fmt: skip
    assert value[("t2", 0, "Grade")] == "G4"
    assert (chunk.page_start, chunk.page_end) == (1, 2)


# --- refusal ---------------------------------------------------------------------------------


def test_ambiguous_record_is_refused_and_nothing_is_activated(db):
    record, manifest = ambiguous_record()
    model = FakeModel()
    with pytest.raises(BException) as exc:
        ingest(record, manifest, db, model=model, cache=InMemoryEmbeddingCache())
    assert exc.value.error_code == ErrorCode.B_SOURCE_MAP_AMBIGUOUS
    assert not exc.value.error.retryable and model.calls == []  # refused before embedding
    with connect(db) as conn:
        assert conn.execute("SELECT state, error_code FROM documents").fetchall() == [
            ("INDEX_FAILED", "B_SOURCE_MAP_AMBIGUOUS")
        ]
        for table in ("chunks", "parent_chunks", "chunk_origins"):
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


@pytest.mark.parametrize("fault", ["table_id", "block_id", "text"])
def test_other_contradictions_are_refused(fault, monkeypatch):
    """Cases A's schema already forbids, or a bug in B: refused all the same."""
    from component_b.chunker import chunker

    record, manifest = load_fixture("handbook_pdf")
    doc = enrich(record, manifest)
    if fault == "table_id":
        doc = doc.model_copy(update={"tables": [*doc.tables, doc.tables[0]]})
    elif fault == "block_id":
        page = doc.pages[0]
        twin = page.blocks[1].model_copy(update={"block_id": doc.pages[1].blocks[0].block_id})
        blocks = [page.blocks[0], twin, *page.blocks[2:]]
        doc.pages[0] = page.model_copy(update={"blocks": blocks})
    else:
        real = chunker.render_table
        monkeypatch.setattr(chunker, "render_table", lambda h, r: real(h, r) + " ")
    with pytest.raises(BException) as exc:
        chunk_with_origins(doc)
    assert exc.value.error_code == ErrorCode.B_SOURCE_MAP_AMBIGUOUS


# --- storage and facade ----------------------------------------------------------------------


def ctx(*principals, tenant="TENANT_ACME"):
    return SearchContext(
        tenant_id=tenant, principals=list(principals), request_id="r", deadline_ms=10_000
    )


@pytest.fixture
def served(db):
    facade.configure(db)
    yield db
    facade.configure(None)


def test_get_origins_is_permission_filtered_and_matches_the_stored_chunks(served):
    db = served
    record, manifest = load_fixture("handbook_pdf")
    ingest(record, manifest, db, model=FakeModel(), cache=InMemoryEmbeddingCache())
    expected = {o.chunk_id: o for _, o in mapped(record, manifest)}
    reader = ctx("group:all-employees", "group:hr", "group:engineering")
    ids = list(reversed(sorted(expected)))

    origins = facade.get_origins(reader, [*ids, "nope"])
    assert [o.chunk_id for o in origins] == ids  # request order, unknown id absent
    assert all(o == expected[o.chunk_id] for o in origins)
    for chunk, origin in zip(facade.get_chunks(reader, ids), origins, strict=True):
        check(record, chunk, origin)

    assert facade.get_origins(ctx("group:nobody"), ids) == []
    assert facade.get_origins(ctx("group:hr", tenant="TENANT_OTHER"), ids) == []
    with pytest.raises(BException) as exc:
        facade.get_origins(None, ids)
    assert exc.value.error_code == ErrorCode.B_CONTEXT_REQUIRED


def test_a_map_that_no_longer_matches_its_chunk_is_not_served(served):
    db = served
    record, manifest = load_fixture("handbook_pdf")
    ingest(record, manifest, db, model=FakeModel(), cache=InMemoryEmbeddingCache())
    ids = [o.chunk_id for _, o in mapped(record, manifest)]
    with connect(db) as conn:
        conn.execute("UPDATE chunks SET text = text || 'x' WHERE chunk_id = %s", (ids[0],))
        conn.commit()
    got = facade.get_origins(ctx("group:all-employees", "group:hr", "group:engineering"), ids)
    assert [o.chunk_id for o in got] == ids[1:]


def test_origins_are_removed_with_their_chunks(db):
    record, manifest = load_fixture("handbook_pdf")
    ingest(record, manifest, db, model=FakeModel(), cache=InMemoryEmbeddingCache())
    with connect(db) as conn:
        count = "SELECT (SELECT count(*) FROM chunks), (SELECT count(*) FROM chunk_origins)"
        chunks, origins = conn.execute(count).fetchone()
        assert chunks == origins > 0
        conn.rollback()
        delete(conn, "DOC001", "v1", tenant_id="TENANT_ACME")
        purge_deleted(conn, 0)
        assert conn.execute(count).fetchone() == (0, 0)


# --- contract files --------------------------------------------------------------------------


def test_contract_fixtures_are_current_and_valid():
    expected = build()
    assert sorted(p.stem for p in OUT_DIR.glob("*.json")) == sorted(expected)
    for name, fixture in expected.items():
        path = OUT_DIR / f"{name}.json"
        assert path.read_text(encoding="utf-8") == render(fixture), "run make_origin_fixtures.py"
        data = json.loads(path.read_text(encoding="utf-8"))
        if name == "ambiguous":
            record = NormalizedDocument.model_validate(data["record"])
            with pytest.raises(BException) as exc:
                mapped(record, IngestionManifest.model_validate(data["manifest"]))
            assert exc.value.error_code == data["expected_error"]["error_code"]
        else:
            origin = ChunkOrigin.model_validate(data["origin"])
            assert origin.exact_digest == exact_digest(data["chunk_text"])
