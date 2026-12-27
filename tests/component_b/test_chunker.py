"""M2 unit tests, on A's fixtures and on synthetic A records (tests/component_b/helpers.py)."""

import hashlib

import pytest

from component_b.chunker import CHUNKER_VERSION, chunk, chunk_id_for, parent_id_for, text_hash
from component_b.chunker import chunker as chunker_module
from component_b.chunker.tokens import count_tokens
from component_b.contracts import ChunkType, ErrorCode
from component_b.errors import BException
from tests.component_b.helpers import (
    ACCEPTED,
    NON_PDF,
    TBL,
    H,
    L,
    P,
    build_doc,
    enriched_fixture,
    paragraph,
)


def page_of(doc, c):
    """The page entry a text chunk came from (PDF: by number)."""
    if c.page_start is not None:
        return doc.pages[c.page_start - 1]
    (page,) = [p for p in doc.pages if p.text[c.char_start : c.char_end] == c.text][:1]
    return page


def test_tokenizer_is_the_bge_wordpiece_tokenizer():
    assert count_tokens("Employees are entitled to 20 days.") == 7
    assert count_tokens("") == 0


# ---- structure ----------------------------------------------------------------------


def test_one_parent_per_section_with_paths_and_headers():
    doc = build_doc(
        [
            [
                H(1, "Leave Policy"),
                H(2, "1 Purpose"),
                P(paragraph(0, 4)),
                H(2, "2 Eligibility"),
                P(paragraph(10, 4)),
            ],
            [H(2, "3 Annual Leave"), P(paragraph(20, 4))],
        ]
    )
    parents, children = chunk(doc)
    assert [p.section_path for p in parents] == [
        ["Leave Policy", "1 Purpose"],
        ["Leave Policy", "2 Eligibility"],
        ["Leave Policy", "3 Annual Leave"],
    ]
    assert [c.page_start for c in children] == [1, 1, 2]
    assert children[2].context_header == "Test Doc > Leave Policy > 3 Annual Leave"
    assert children[2].chunk_type is ChunkType.TEXT
    assert children[2].metadata.access_control == ["group:all-employees"]
    assert children[2].metadata.trace_id == "TRACE-TEST"


def test_header_does_not_repeat_the_title_when_the_path_starts_with_it():
    doc = build_doc([[H(1, "Test Doc"), H(2, "Intro"), P(paragraph(0, 4))]])
    assert chunk(doc)[1][0].context_header == "Test Doc > Intro"


@pytest.mark.parametrize("name", ACCEPTED)
def test_text_children_are_exact_page_slices_within_limits(name):
    doc = enriched_fixture(name)
    parents, children = chunk(doc)
    assert children
    parent_ids = {p.parent_id for p in parents}
    for c in children:
        assert c.parent_id in parent_ids
        assert 0 < c.token_count <= 400 and c.token_count == count_tokens(c.text)
        assert c.page_start is not None or c.locator is not None
        if c.chunk_type is ChunkType.TEXT:
            page = page_of(doc, c)
            assert page.text[c.char_start : c.char_end] == c.text
            assert c.text == c.text.strip()


@pytest.mark.parametrize(
    "name", ["handbook_pdf", "handbook_docx", "handbook_html", "pay_txt", "redacted"]
)
def test_every_non_heading_non_table_character_is_covered(name):
    doc = enriched_fixture(name)
    _, children = chunk(doc)
    for page in doc.pages:
        covered: set[int] = set()
        for c in children:
            if c.chunk_type is ChunkType.TEXT and page_of(doc, c) is page:
                covered.update(range(c.char_start, c.char_end))
        skipped: set[int] = set()
        for b in page.blocks:
            if b.type in ("heading", "table"):
                skipped.update(range(b.char_start, b.char_end))
        for i, ch in enumerate(page.text):
            assert ch.isspace() or i in skipped or i in covered, (name, page.page_index, i)


def test_headings_and_table_blocks_are_not_text_chunks():
    doc = enriched_fixture("handbook_pdf")
    _, children = chunk(doc)
    text_children = [c for c in children if c.chunk_type is ChunkType.TEXT]
    assert text_children
    assert all("Employee level:" not in c.text for c in text_children)  # table block skipped
    assert all("4.2 Leave Policy" not in c.text for c in text_children)  # heading excluded


def test_no_heading_path_gives_one_synthetic_parent_per_page():
    doc = build_doc([[P(paragraph(0, 4))], [P(paragraph(9, 4))]])
    parents, _ = chunk(doc)
    assert [p.section_path for p in parents] == [["Page 1"], ["Page 2"]]
    assert [(p.page_start, p.page_end) for p in parents] == [(1, 1), (2, 2)]


def test_no_heading_path_without_page_numbers_is_a_segment():
    doc = build_doc([[P("tiny one.")], [P("tiny two.")]], source_type="txt")
    parents, children = chunk(doc)
    assert [p.section_path for p in parents] == [["Segment 1"], ["Segment 2"]]  # never merged
    assert all(c.page_start is None and c.locator is not None for c in children)


def test_text_before_the_first_heading_gets_a_synthetic_section():
    doc = build_doc([[P(paragraph(0, 4)), H(1, "Chapter One"), P(paragraph(8, 4))]])
    parents, _ = chunk(doc)
    assert [p.section_path for p in parents] == [["Page 1"], ["Chapter One"]]


def test_blank_pages_are_skipped():
    parents, children = chunk(build_doc([[], [P("Real content on page two.")]]))
    assert len(parents) == 1 and children[0].page_start == 2


def test_section_spanning_pages_is_one_parent_but_children_stay_on_one_page():
    doc = build_doc([[H(1, "A"), P(paragraph(0, 5, 14))], [P(paragraph(100, 5, 14))]])
    parents, children = chunk(doc)
    assert len(parents) == 1
    assert (parents[0].page_start, parents[0].page_end) == (1, 2)
    assert {c.page_start for c in children} == {1, 2}
    for c in children:
        assert c.page_start == c.page_end
        assert doc.pages[c.page_start - 1].text[c.char_start : c.char_end] == c.text


def test_nested_headings_build_section_paths():
    doc = build_doc(
        [
            [
                H(1, "Top"),
                P(paragraph(50, 4)),
                H(2, "Child one"),
                P(paragraph(0, 4)),
                H(2, "Sibling"),
                P(paragraph(10, 4)),
            ]
        ]
    )
    parents, _ = chunk(doc)
    assert [p.section_path for p in parents] == [["Top"], ["Top", "Child one"], ["Top", "Sibling"]]


# ---- locators ------------------------------------------------------------------------


@pytest.mark.parametrize("name", NON_PDF)
def test_non_pdf_chunks_have_a_locator_and_no_page(name):
    parents, children = chunk(enriched_fixture(name))
    for c in children:
        assert c.page_start is None and c.page_end is None
        assert c.locator is not None
    assert all(p.page_start is None and p.locator is not None for p in parents)


def test_pdf_chunks_have_page_and_a_page_locator():
    _, children = chunk(enriched_fixture("handbook_pdf"))
    for c in children:
        assert c.page_start == c.page_end == c.locator.start
        assert c.locator.kind == "page"


def test_html_chunk_locator_is_the_element_ref():
    _, children = chunk(enriched_fixture("handbook_html"))
    refs = {c.locator.ref for c in children}
    assert all(r and r.startswith(("/html", "#")) for r in refs)
    assert "/html[1]/body[1]/p[1]" in refs  # the element the text came from


def test_docx_chunk_locator_spans_the_blocks_it_covers():
    doc = build_doc(
        [[H(1, "Sec"), P("First paragraph here."), P("Second paragraph here."), P("Third one.")]],
        source_type="docx",
    )
    (c,) = chunk(doc)[1]
    # blocks are numbered 1..4 by the builder (heading is 1); the chunk covers 2..4
    assert (c.locator.kind, c.locator.start, c.locator.end) == ("paragraphs", 2, 4)


# ---- tiny sections -------------------------------------------------------------------


def test_tiny_sections_merge_into_next_and_keep_both_titles():
    doc = build_doc(
        [[H(1, "A1"), P("Short one."), H(1, "B2"), P("Short two."), H(1, "C3"), P(paragraph(0, 5))]]
    )
    parents, children = chunk(doc)
    assert len(parents) == 1
    assert parents[0].section_path == ["C3"]
    assert "Short one." in parents[0].text and "Short two." in parents[0].text
    assert children[0].context_header == "Test Doc > A1 + B2 + C3"
    assert "Short one." in children[0].text


def test_trailing_tiny_section_stays_alone():
    doc = build_doc([[H(1, "A1"), P(paragraph(0, 5)), H(1, "B2"), P("Tiny end.")]])
    assert [p.section_path for p in chunk(doc)[0]] == [["A1"], ["B2"]]


# ---- splitting, overlap, windows -----------------------------------------------------


def test_big_section_splits_within_limits_with_sentence_overlap():
    doc = build_doc([[H(1, "Big"), P(paragraph(0, 60, 18))]])
    _, children = chunk(doc)
    assert len(children) > 3
    assert all(0 < c.token_count <= 400 for c in children)
    assert max(c.token_count for c in children) <= 256 + 60
    for prev, nxt in zip(children, children[1:], strict=False):
        assert nxt.text.startswith(prev.text.split(". ")[-1])
        assert nxt.char_start < prev.char_end  # overlap


def test_paragraphs_that_fit_are_kept_whole():
    paras = [paragraph(i * 10, 8, 14) for i in range(6)]
    doc = build_doc([[H(1, "Sec"), *[P(p) for p in paras]]])
    _, children = chunk(doc)
    for p in paras:
        assert any(p in c.text for c in children)


def test_sentence_longer_than_max_is_split_into_token_windows():
    long = "Start " + " ".join(f"w{i}" for i in range(900)) + "."
    doc = build_doc([[H(1, "Long"), P(long)]])
    _, children = chunk(doc)
    assert len(children) >= 3
    for c in children:
        assert c.split_reason == "long_sentence" and c.token_count <= 400
        assert doc.pages[0].text[c.char_start : c.char_end] == c.text
    assert children[0].char_end > children[1].char_start  # windows overlap
    assert children[-1].char_end == len(doc.pages[0].text)


def test_parent_above_max_tokens_is_split_with_distinct_ids():
    doc = build_doc([[H(1, "Huge"), *[P(paragraph(i * 20, 8, 20)) for i in range(14)]]])
    parents, children = chunk(doc)
    assert len(parents) >= 2
    assert all(p.section_path == ["Huge"] for p in parents)
    assert len({p.parent_id for p in parents}) == len(parents)
    assert all(count_tokens(p.text) <= 1200 for p in parents)
    assert {c.parent_id for c in children} == {p.parent_id for p in parents}


def test_list_stays_with_introducing_sentence():
    doc = build_doc(
        [
            [
                H(1, "Docs"),
                P("You must submit:"),
                L("- passport copy\n- signed form\n- two photographs"),
                P(paragraph(0, 3)),
            ]
        ]
    )
    _, children = chunk(doc)
    assert "You must submit:" in children[0].text and "two photographs" in children[0].text


# ---- duplicates ----------------------------------------------------------------------


def test_exact_duplicate_children_in_one_section_are_dropped_keeping_first():
    dup = paragraph(0, 30, 18)  # long enough that each paragraph is several children
    _, children = chunk(build_doc([[H(1, "Sec"), P(dup), P(dup)]]))
    hashes = [c.text_hash for c in children]
    assert len(hashes) == len(set(hashes))
    assert [c.ordinal for c in children] == list(range(len(children)))


def test_same_text_in_different_sections_is_kept():
    para = paragraph(0, 6)
    _, children = chunk(build_doc([[H(1, "One"), P(para), H(1, "Two"), P(para)]]))
    assert [c.section_path for c in children] == [["One"], ["Two"]]


# ---- tables --------------------------------------------------------------------------


def test_table_25_rows_gives_groups_of_10_with_header_and_caption():
    doc = enriched_fixture("table_25_rows")
    (table,) = doc.tables
    _, children = chunk(doc)
    tchunks = [c for c in children if c.chunk_type is ChunkType.TABLE]
    assert [len(c.text.splitlines()) - 1 for c in tchunks] == [10, 10, 5]
    header = " | ".join(table.header_row)
    for c in tchunks:
        assert c.text.splitlines()[0] == header
        assert c.section_path == ["Employee Directory"]  # A's table heading_path
        assert c.context_header == "Employee Directory > Table 1: Employees by department"
        assert c.page_start == c.page_end == 1 and c.locator.kind == "page"
    rows = [line for c in tchunks for line in c.text.splitlines()[1:]]
    assert rows == [" | ".join(r) for r in table.rows]  # none lost, split or repeated


def test_table_without_caption_uses_a_heading_path_context_only():
    doc = enriched_fixture("handbook_pdf")
    _, children = chunk(doc)
    (t,) = [c for c in children if c.chunk_type is ChunkType.TABLE]
    assert t.context_header == (
        "Employee Handbook 2026 > Employee Handbook > 4 Employee Benefits > 4.2 Leave Policy"
    )
    assert t.text.splitlines()[0] == "Employee level | Annual leave"
    assert t.page_start == 2


@pytest.mark.parametrize("name", ACCEPTED)
def test_every_table_in_the_record_is_chunked(name):
    doc = enriched_fixture(name)
    _, children = chunk(doc)
    tchunks = [c for c in children if c.chunk_type is ChunkType.TABLE]
    for table in doc.tables:
        want = [" | ".join(r) for r in table.rows]
        got = [line for c in tchunks for line in c.text.splitlines()[1:]]
        if table.rows:
            assert all(w in got for w in want)
    if doc.tables:
        assert tchunks


def test_table_rows_never_split_when_group_hits_token_cap():
    rows = [[f"r{i}", " ".join(f"cell{j}" for j in range(60))] for i in range(12)]
    doc = build_doc(
        [[H(1, "Tbl"), P("Some text here for the page."), TBL("t1", ["id", "text"], rows)]]
    )
    _, children = chunk(doc)
    tchunks = [c for c in children if c.chunk_type is ChunkType.TABLE]
    assert len(tchunks) > 2 and all(c.token_count <= 400 for c in tchunks)
    assert sum(len(c.text.splitlines()) - 1 for c in tchunks) == 12
    assert all(c.context_header == "Test Doc > Tbl" for c in tchunks)


def test_non_pdf_table_chunk_has_locator_not_page():
    _, children = chunk(enriched_fixture("handbook_docx"))
    (t,) = [c for c in children if c.chunk_type is ChunkType.TABLE]
    assert t.page_start is None and t.locator.kind == "paragraphs"


def test_csv_is_all_table_chunks():
    _, children = chunk(enriched_fixture("leave_csv"))
    assert {c.chunk_type for c in children} == {ChunkType.TABLE}
    assert children[0].section_path == ["Segment 1"]


def test_single_oversized_table_row_is_a_chunk_invariant_error():
    doc = build_doc([[TBL("t1", ["a"], [[" ".join(f"w{i}" for i in range(500))]])]])
    with pytest.raises(BException) as exc:
        chunk(doc)
    assert exc.value.error.error_code is ErrorCode.B_CHUNK_INVARIANT


def test_table_parent_exists_and_holds_all_rows():
    doc = enriched_fixture("table_25_rows")
    parents, children = chunk(doc)
    ids = {c.parent_id for c in children if c.chunk_type is ChunkType.TABLE}
    parent = next(p for p in parents if p.parent_id in ids)
    assert parent.text.startswith("Table 1: Employees by department") and "E025" in parent.text


# ---- ids -----------------------------------------------------------------------------


def test_id_formulas():
    """chunk_id and parent_id hash tenant_id and generation_id too (docs section 24)."""
    doc = enriched_fixture("handbook_pdf")
    parents, children = chunk(doc)
    c, p = children[0], parents[0]
    tenant, gen = doc.tenant_id, doc.generation.generation_id
    path = "/".join(c.section_path)
    key = f"{tenant}|{gen}|DOC001|v1|{path}|{c.ordinal}|{CHUNKER_VERSION}"
    assert c.chunk_id == hashlib.sha256(key.encode()).hexdigest()[:20]
    pkey = f"{tenant}|{gen}|DOC001|v1|{'/'.join(p.section_path)}|parent|{CHUNKER_VERSION}"
    assert p.parent_id == hashlib.sha256(pkey.encode()).hexdigest()[:20]
    assert chunk_id_for(tenant, gen, "DOC001", "v1", tuple(c.section_path), c.ordinal) == c.chunk_id
    assert parent_id_for(tenant, gen, "DOC001", "v1", tuple(p.section_path), 0) == p.parent_id
    assert c.text_hash == text_hash(c.text) and len(c.chunk_id) == 20


def test_text_hash_normalises_whitespace():
    assert text_hash("a  b\n c") == text_hash(" a b c ")
    assert text_hash("a b") != text_hash("a c")


@pytest.mark.parametrize("name", ACCEPTED)
def test_running_twice_gives_identical_output(name):
    doc = enriched_fixture(name)
    assert chunk(doc) == chunk(doc)


def test_chunker_version_changes_ids(monkeypatch):
    doc = enriched_fixture("handbook_pdf")
    before = [c.chunk_id for c in chunk(doc)[1]]
    monkeypatch.setattr(chunker_module, "CHUNKER_VERSION", "chunker-9.9.9")
    assert set(before).isdisjoint(c.chunk_id for c in chunk(doc)[1])


def test_v2_changes_only_the_changed_text():
    v1 = chunk(enriched_fixture("handbook_pdf"))[1]
    v2 = chunk(enriched_fixture("handbook_pdf_v2"))[1]
    assert {c.chunk_id for c in v1}.isdisjoint(c.chunk_id for c in v2)  # version is in the ID
    assert len(v1) == len(v2)
    for a, b in zip(v1, v2, strict=True):
        assert (a.text_hash == b.text_hash) == ("20 days" not in a.text)  # unchanged = cache hit
        assert b.document_version == "v2"
    assert any("24 days" in c.text for c in v2)


def test_duplicate_heading_text_still_gives_unique_ids():
    doc = build_doc([[H(1, "Notes"), P(paragraph(0, 6)), H(1, "Notes"), P(paragraph(50, 6))]])
    parents, children = chunk(doc)
    assert len({p.parent_id for p in parents}) == len(parents) == 2
    assert len({c.chunk_id for c in children}) == len(children)


def test_tiny_section_is_not_merged_into_a_non_sibling():
    doc = build_doc([[H(1, "Ch1"), H(2, "Tiny"), P("Short."), H(1, "Ch2"), P(paragraph(0, 5))]])
    parents, _ = chunk(doc)
    assert [p.section_path for p in parents] == [["Ch1", "Tiny"], ["Ch2"]]


# ---- source block ids ------------------------------------------------------------------


@pytest.mark.parametrize("name", ACCEPTED)
def test_every_chunk_has_source_block_ids_that_exist_in_a_record(name):
    doc = enriched_fixture(name)
    _, children = chunk(doc)
    all_ids = {b.block_id for p in doc.pages for b in p.blocks}
    for c in children:
        ids = c.metadata.source_block_ids
        assert ids and len(ids) == len(set(ids))
        assert set(ids) <= all_ids


@pytest.mark.parametrize("name", ACCEPTED)
def test_source_block_ids_trace_back_like_a_trace_passage(name):
    """A's trace_passage finds a passage by `sentence in block.text`; the block it finds must be
    one of the chunk's source_block_ids."""
    doc = enriched_fixture(name)
    _, children = chunk(doc)
    blocks = {b.block_id: b for p in doc.pages for b in p.blocks}
    for c in children:
        if c.chunk_type is not ChunkType.TEXT:
            continue
        for bid, blk in blocks.items():
            if not blk.skip_for_text and blk.text and blk.text in c.text:
                assert bid in c.metadata.source_block_ids
        for bid in c.metadata.source_block_ids:  # and nothing unrelated is listed
            assert blocks[bid].type != "table"
            page = doc.pages[blocks[bid].page_index]
            assert blocks[bid].char_start < c.char_end and blocks[bid].char_end > c.char_start
            assert page.text[c.char_start : c.char_end] == c.text


def test_a_chunk_spanning_blocks_lists_all_of_them():
    doc = build_doc([[H(1, "Sec"), P("First paragraph here."), P("Second paragraph here.")]])
    (c,) = chunk(doc)[1]
    assert c.metadata.source_block_ids == ["p1-b2", "p1-b3"]


def test_table_chunks_list_the_table_block():
    doc = enriched_fixture("handbook_pdf")
    (t,) = [c for c in chunk(doc)[1] if c.chunk_type is ChunkType.TABLE]
    assert t.metadata.source_block_ids == ["p2-b3"]


def test_a_table_block_in_the_middle_of_a_page_never_ends_up_in_text_chunks():
    table = TBL("t1", ["a", "b"], [["x1", "y1"], ["x2", "y2"]])
    doc = build_doc([[H(1, "Sec"), P(paragraph(0, 2)), table, P(paragraph(9, 2))]])
    _, children = chunk(doc)
    table_text = doc.pages[0].blocks[2].text
    text_children = [c for c in children if c.chunk_type is ChunkType.TEXT]
    assert len(text_children) == 2  # the table splits the run
    assert all(table_text not in c.text and "a: x1" not in c.text for c in text_children)
    assert [c.metadata.source_block_ids for c in text_children] == [["p1-b2"], ["p1-b4"]]
