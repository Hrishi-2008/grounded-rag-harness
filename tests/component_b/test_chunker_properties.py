"""Hypothesis property tests: invariants must hold on random A records (built with the real A
models, then run through the adapter, M1 and the chunker)."""

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from component_b.chunker import chunk
from component_b.chunker.tokens import count_tokens
from component_b.contracts import ChunkType, EnrichedDocument
from component_b.metadata import enrich
from tests.component_b.helpers import TBL, VOCAB, H, P, a_record, default_manifest

word = st.sampled_from(VOCAB)
short_sentence = st.builds(
    lambda first, rest: f"{first.capitalize()} {' '.join(rest)}.",
    word,
    st.lists(word, min_size=1, max_size=40),
)
# Rare sentence longer than the 400-token max, to exercise token windows.
long_sentence = st.lists(word, min_size=410, max_size=520).map(
    lambda ws: f"{ws[0].capitalize()} {' '.join(ws[1:])}."
)
sentence_st = st.one_of(*([short_sentence] * 9), long_sentence)
paragraph_st = st.lists(sentence_st, min_size=1, max_size=6).map(" ".join)


@st.composite
def documents(draw) -> EnrichedDocument:
    source_type = draw(st.sampled_from(["pdf", "pdf", "docx", "html"]))
    pages = []
    headings = 0
    for _ in range(draw(st.integers(1, 3))):
        page = []
        for _ in range(draw(st.integers(0, 5))):
            kind = draw(st.integers(0, 4))
            if kind == 0:
                headings += 1
                page.append(H(draw(st.integers(1, 3)), f"Heading {headings} {draw(word)}"))
            else:
                page.append(P(draw(paragraph_st)))
        pages.append(page)
    if draw(st.booleans()):  # one table, on a random page
        ncols = draw(st.integers(1, 3))
        rows = [[draw(word) for _ in range(ncols)] for _ in range(draw(st.integers(1, 30)))]
        caption = draw(st.one_of(st.none(), st.just("Table 1: Things")))
        table = TBL("t1", [f"col{i}" for i in range(ncols)], rows, caption)
        page = pages[draw(st.integers(0, len(pages) - 1))]
        page.insert(draw(st.integers(0, len(page))), table)  # anywhere on the page
    return enrich(a_record(pages, source_type=source_type), default_manifest())


PROPS = settings(
    max_examples=40,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)


@PROPS
@given(documents())
def test_chunk_invariants(doc):
    parents, children = chunk(doc)
    parent_ids = {p.parent_id for p in parents}
    assert len(parent_ids) == len(parents)
    assert len({c.chunk_id for c in children}) == len(children)
    pdf = doc.source_type == "pdf"

    for p in parents:
        assert p.text.strip()
        assert p.page_start is not None or p.locator is not None

    for c in children:
        assert c.text.strip(), "no empty chunk"
        assert c.token_count == count_tokens(c.text)
        assert 1 <= c.token_count <= 400, "no child over 400 tokens"
        assert c.page_start is not None or c.locator is not None, "page or locator"
        assert (c.page_start is not None) == pdf
        assert c.parent_id in parent_ids
        assert c.metadata.source_block_ids, "at least one source block id"
        if c.chunk_type is ChunkType.TEXT:
            assert c.page_start == c.page_end or not pdf
            if pdf:
                assert doc.pages[c.page_start - 1].text[c.char_start : c.char_end] == c.text
            else:
                assert any(p.text[c.char_start : c.char_end] == c.text for p in doc.pages)
        else:
            assert c.text.startswith("col0")


@PROPS
@given(documents())
def test_chunking_twice_gives_identical_ids_and_content(doc):
    first = chunk(doc)
    second = chunk(doc)
    assert [c.chunk_id for c in first[1]] == [c.chunk_id for c in second[1]]
    assert [p.parent_id for p in first[0]] == [p.parent_id for p in second[0]]
    assert first == second


@PROPS
@given(documents())
def test_table_rows_are_preserved_in_order_and_table_blocks_are_not_text(doc):
    _, children = chunk(doc)
    got = [
        line
        for c in children
        if c.chunk_type is ChunkType.TABLE
        for line in c.text.splitlines()[1:]
    ]
    expected = [" | ".join(r) for t in doc.tables for r in t.rows]
    if len(set(expected)) == len(expected):  # identical row groups are de-duplicated
        assert got == expected
    for blk in (b for p in doc.pages for b in p.blocks if b.skip_for_text):
        assert all(blk.text not in c.text for c in children if c.chunk_type is ChunkType.TEXT)
