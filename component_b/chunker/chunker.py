"""M2 Structure-Aware Chunker (docs/component_b.md section 4, M2). Pure Python, deterministic.

Input is the EnrichedDocument built from Component A's blocks (docs/component_b.md,
"Integration with Component A").

Design notes
- A *body* is the run of paragraph/list blocks under one heading path (the heading itself is
  excluded). Blocks with no heading path become a synthetic body, one per page ("Page N", or
  "Segment N" for formats without page numbers).
- Table blocks are skipped for text; tables are chunked from `doc.tables` only.
- Bodies under MIN_SECTION_TOKENS are merged into the next body (the merged parent keeps the
  next body's section_path; the merged titles appear in the context header).
- A parent is one body (or merged group), split at paragraph groups above PARENT_MAX_TOKENS.
- Children never cross a page entry, so `page.text[char_start:char_end] == text` always holds.
"""

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field

from component_b.contracts import (
    ChildChunk,
    ChunkMetadata,
    ChunkOrigin,
    ChunkType,
    EnrichedDocument,
    ErrorCode,
    InputPage,
    InputTable,
    Locator,
    ParentChunk,
)
from component_b.errors import raise_b

from .config import (
    CHILD_MAX_TOKENS,
    CHILD_TARGET_TOKENS,
    CHUNKER_VERSION,
    MIN_SECTION_TOKENS,
    OVERLAP_MAX_TOKENS,
    PARENT_MAX_TOKENS,
    TABLE_ROWS_PER_CHUNK,
)
from .origin import Source, TableSource, TextSource, build_origins, render_table
from .text import Span, split_sentences, split_token_windows
from .tokens import count_tokens

STAGE = "M2_chunker"
_WS_RUN = re.compile(r"\s+")


# --------------------------------------------------------------------------- helpers


def normalize(text: str) -> str:
    return _WS_RUN.sub(" ", text).strip()


def text_hash(text: str) -> str:
    return "sha256:" + hashlib.sha256(normalize(text).encode("utf-8")).hexdigest()


def _sha20(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]


def chunk_id_for(
    tenant_id: str,
    generation_id: str,
    document_id: str,
    version: str,
    path: tuple[str, ...],
    ordinal: int,
) -> str:
    # tenant and generation are part of the identity: the same text under another tenant, ACL or
    # policy is another chunk (docs section 24).
    key = f"{tenant_id}|{generation_id}|{document_id}|{version}|{'/'.join(path)}|{ordinal}"
    return _sha20(f"{key}|{CHUNKER_VERSION}")


def parent_id_for(
    tenant_id: str,
    generation_id: str,
    document_id: str,
    version: str,
    path: tuple[str, ...],
    index: int,
) -> str:
    # The first parent of a path is "parent"; further parents of the same path (size split or
    # repeated heading) get "parent~1", "parent~2", ... so IDs stay unique.
    tag = "parent" if index == 0 else f"parent~{index}"
    key = f"{tenant_id}|{generation_id}|{document_id}|{version}|{'/'.join(path)}|{tag}"
    return _sha20(f"{key}|{CHUNKER_VERSION}")


def _header(title: str, path: tuple[str, ...], extra: str | None = None) -> str:
    parts = list(path) if path and path[0] == title else [title, *path]
    if extra:
        parts.append(extra)
    return " > ".join(parts)


# --------------------------------------------------------------------------- section bodies


def _synthetic_label(page: InputPage) -> str:
    if page.page_number is not None:
        return f"Page {page.page_number}"
    return f"Segment {page.page_index + 1}"


def merge_locators(a: Locator, b: Locator) -> Locator:
    """Locator covering two neighbouring blocks: the widest range of the same kind (the first
    block's ref and label are kept; two HTML elements keep the first)."""
    if a.kind != b.kind or None in (a.start, a.end, b.start, b.end):
        return a
    return Locator(
        kind=a.kind,
        start=min(a.start, b.start),
        end=max(a.end, b.end),
        ref=a.ref,
        page_label=a.page_label,
    )


@dataclass(frozen=True)
class Para:
    page_index: int
    start: int
    end: int
    locator: Locator
    run: int = 0  # raised at every skipped table block: a child never spans one


@dataclass
class Body:
    path: tuple[str, ...]
    leaf: str
    paras: list[Para] = field(default_factory=list)
    tokens: int = 0
    synthetic: bool = False


def _build_bodies(doc: EnrichedDocument) -> list[Body]:
    bodies: list[Body] = []
    active: Body | None = None
    run = 0
    for page in doc.pages:
        synthetic: Body | None = None
        for blk in page.blocks:
            if blk.skip_for_text:
                run += 1  # table text is chunked from tables[]; keep it out of text children
                continue
            if blk.type == "heading":
                path = tuple(blk.heading_path) or (blk.text,)
                active = Body(path=path, leaf=blk.text)
                bodies.append(active)
                continue
            if count_tokens(blk.text) == 0:
                continue
            if blk.heading_path:
                path = tuple(blk.heading_path)
                if active is None or active.path != path:
                    active = Body(path=path, leaf=path[-1])
                    bodies.append(active)
                target = active
            else:
                if synthetic is None:
                    label = _synthetic_label(page)
                    synthetic = Body(path=(label,), leaf=label, synthetic=True)
                    bodies.append(synthetic)
                target = synthetic
            para = Para(page.page_index, blk.char_start, blk.char_end, blk.locator, run)
            last = target.paras[-1] if target.paras else None
            if (
                last is not None
                and last.page_index == para.page_index
                and last.run == para.run
                and page.text[last.start : last.end].endswith(":")
            ):
                # A list stays with the sentence that introduces it.
                para = Para(
                    page.page_index,
                    last.start,
                    para.end,
                    merge_locators(last.locator, para.locator),
                )
                target.paras[-1] = para
            else:
                target.paras.append(para)
    for b in bodies:
        b.tokens = sum(count_tokens(doc.pages[p.page_index].text[p.start : p.end]) for p in b.paras)
    return [b for b in bodies if b.paras]


def _merge_tiny(bodies: list[Body]) -> list[list[Body]]:
    """Merge a body under MIN_SECTION_TOKENS into the next *sibling* (same parent heading).
    Headingless (synthetic) bodies are never merged: one parent per page."""
    groups: list[list[Body]] = []
    pending: list[Body] = []
    pending_tokens = 0
    for b in bodies:
        if pending and (b.synthetic or pending[-1].path[:-1] != b.path[:-1]):
            groups.append(pending)  # the next body is not a sibling: the tiny one stays alone
            pending, pending_tokens = [], 0
        if b.synthetic:
            groups.append([b])
            continue
        pending.append(b)
        pending_tokens += b.tokens
        if pending_tokens >= MIN_SECTION_TOKENS:
            groups.append(pending)
            pending, pending_tokens = [], 0
    if pending:
        groups.append(pending)
    return groups


# --------------------------------------------------------------------------- child splitting


@dataclass(frozen=True)
class Piece:
    start: int
    end: int
    split_reason: str | None = None


def _last_sentence(text: str, start: int, end: int) -> Span | None:
    sents = split_sentences(text, start, end)
    return sents[-1] if sents else None


def _split_run(text: str, paras: list[Span]) -> list[Piece]:
    """Split consecutive paragraphs of one page into child spans: paragraphs first, then
    sentences for a paragraph above the target, then token windows for a sentence above the
    max. Adjacent pieces are packed up to the target; the last sentence of a child is repeated
    at the start of the next one."""
    units: list[Piece] = []
    for s, e in paras:
        if count_tokens(text[s:e]) <= CHILD_TARGET_TOKENS:
            units.append(Piece(s, e))
            continue
        for a, b in split_sentences(text, s, e):
            if count_tokens(text[a:b]) <= CHILD_MAX_TOKENS:
                units.append(Piece(a, b))
            else:
                units.extend(
                    Piece(w0, w1, "long_sentence") for w0, w1 in split_token_windows(text, a, b)
                )

    out: list[Piece] = []
    cs = ce = -1
    open_ = False
    prev_last: Span | None = None

    def flush() -> None:
        nonlocal open_, prev_last
        if open_:
            out.append(Piece(cs, ce))
            prev_last = _last_sentence(text, cs, ce)
            open_ = False

    for u in units:
        if u.split_reason:  # windows stand alone and carry their own overlap
            flush()
            out.append(u)
            prev_last = None
            continue
        if open_ and count_tokens(text[cs : u.end]) <= CHILD_TARGET_TOKENS:
            ce = u.end
            continue
        flush()
        cs, ce, open_ = u.start, u.end, True
        if (
            prev_last
            and count_tokens(text[prev_last[0] : prev_last[1]]) <= OVERLAP_MAX_TOKENS
            and count_tokens(text[prev_last[0] : u.end]) <= CHILD_MAX_TOKENS
        ):
            cs = prev_last[0]
    flush()
    return out


# --------------------------------------------------------------------------- tables


def _group_pages(
    table: InputTable, groups: list[list[list[str]]]
) -> list[tuple[int | None, int | None]]:
    """First and last page of each row group (they differ for a table that continues on the next
    page and a group straddles the break)."""
    if not table.row_pages:
        return [(table.page_number, table.page_number)] * len(groups)
    out, i = [], 0
    for g in groups:
        pages = table.row_pages[i : i + len(g)]
        i += len(g)
        out.append((min(pages), max(pages)))
    return out


def _table_groups(doc: EnrichedDocument, table: InputTable) -> list[list[list[str]]]:
    """Row groups of up to TABLE_ROWS_PER_CHUNK rows; a group shrinks if header + rows would
    exceed the max. A row is never split."""
    groups: list[list[list[str]]] = []
    cur: list[list[str]] = []
    for row in table.rows:
        trial = [*cur, row]
        fits = count_tokens(render_table(table.header_row, trial)) <= CHILD_MAX_TOKENS
        if cur and (len(cur) >= TABLE_ROWS_PER_CHUNK or not fits):
            groups.append(cur)
            cur, trial = [], [row]
            fits = count_tokens(render_table(table.header_row, trial)) <= CHILD_MAX_TOKENS
        if not fits:
            raise_b(
                ErrorCode.B_CHUNK_INVARIANT,
                f"A single row of table {table.table_id} exceeds {CHILD_MAX_TOKENS} tokens "
                "with its header; rows are never split.",
                stage=STAGE,
                document_id=doc.document_id,
                document_version=doc.document_version,
            )
        cur = trial
    if cur:
        groups.append(cur)
    return groups


# --------------------------------------------------------------------------- assembly


@dataclass
class _Draft:
    text: str
    page_number: int | None
    char_start: int | None
    char_end: int | None
    chunk_type: ChunkType
    locator: Locator
    block_ids: list[str]
    source: Source
    page_end: int | None = None
    split_reason: str | None = None


class _Builder:
    def __init__(self, doc: EnrichedDocument) -> None:
        self.doc = doc
        self.parents: list[ParentChunk] = []
        self.children: list[ChildChunk] = []
        self.sources: dict[str, Source] = {}  # chunk_id -> where the chunk was taken from
        self._parent_idx: Counter[tuple[str, ...]] = Counter()
        self._ordinal: Counter[tuple[str, ...]] = Counter()
        self._seen: set[tuple[tuple[str, ...], str]] = set()
        self._metadata = ChunkMetadata(
            doc_type=doc.doc_type,
            title=doc.title,
            trust_level=doc.trust_level,
            effective_date=doc.effective_date,
            owner_department=doc.owner_department,
            access_control=doc.access_control,
            acl_version=1,
            trace_id=doc.trace_id,
            source_block_ids=["-"],  # placeholder, replaced per chunk
        )

    def add_parent(
        self,
        path: tuple[str, ...],
        text: str,
        page_start: int | None,
        page_end: int | None,
        locator: Locator,
    ) -> str:
        d = self.doc
        pid = parent_id_for(
            d.tenant_id, d.generation.generation_id, d.document_id, d.document_version, path,
            self._parent_idx[path],
        )  # fmt: skip
        self._parent_idx[path] += 1
        self.parents.append(
            ParentChunk(
                parent_id=pid,
                document_id=d.document_id,
                document_version=d.document_version,
                text=text,
                section_path=list(path),
                page_start=page_start,
                page_end=page_end,
                locator=locator,
            )
        )
        return pid

    def add_children(
        self, parent_id: str, path: tuple[str, ...], header: str, drafts: list[_Draft]
    ) -> None:
        d = self.doc
        for dr in drafts:
            h = text_hash(dr.text)
            key = (path, h)
            if key in self._seen:  # exact duplicate inside one section: keep the first
                continue
            self._seen.add(key)
            ordinal = self._ordinal[path]
            self._ordinal[path] += 1
            self.children.append(
                ChildChunk(
                    chunk_id=chunk_id_for(
                        d.tenant_id,
                        d.generation.generation_id,
                        d.document_id,
                        d.document_version,
                        path,
                        ordinal,
                    ),  # fmt: skip
                    parent_id=parent_id,
                    document_id=d.document_id,
                    document_version=d.document_version,
                    tenant_id=d.tenant_id,
                    text=dr.text,
                    context_header=header,
                    chunk_type=dr.chunk_type,
                    section_path=list(path),
                    page_start=dr.page_number,
                    page_end=dr.page_end if dr.page_end is not None else dr.page_number,
                    locator=dr.locator,
                    char_start=dr.char_start,
                    char_end=dr.char_end,
                    ordinal=ordinal,
                    token_count=count_tokens(dr.text),
                    text_hash=h,
                    split_reason=dr.split_reason,
                    metadata=self._metadata.model_copy(update={"source_block_ids": dr.block_ids}),
                    chunker_version=CHUNKER_VERSION,
                )
            )
            self.sources[self.children[-1].chunk_id] = dr.source


def _fold_locators(locs: list[Locator]) -> Locator:
    out = locs[0]
    for loc in locs[1:]:
        out = merge_locators(out, loc)
    return out


def _numbers(pages: list[int | None]) -> tuple[int | None, int | None]:
    nums = [n for n in pages if n is not None]
    return (min(nums), max(nums)) if nums else (None, None)


def _text_parents(b: _Builder, doc: EnrichedDocument, groups: list[list[Body]]) -> None:
    for group in groups:
        primary = group[-1]
        earlier = [g.leaf for g in group[:-1] if g.leaf != primary.leaf]
        extra = " + ".join([*earlier, primary.leaf]) if earlier else None
        header_path = primary.path[:-1] if extra else primary.path
        header = _header(doc.title, header_path, extra)

        def ptext(p: Para) -> str:
            return doc.pages[p.page_index].text[p.start : p.end]

        # Parent pieces: consecutive paragraphs up to PARENT_MAX_TOKENS.
        pieces: list[list[Para]] = []
        cur: list[Para] = []
        cur_tokens = 0
        for p in (p for g in group for p in g.paras):
            t = count_tokens(ptext(p))
            if cur and cur_tokens + t > PARENT_MAX_TOKENS:
                pieces.append(cur)
                cur, cur_tokens = [], 0
            cur.append(p)
            cur_tokens += t
        pieces.append(cur)

        for piece in pieces:
            numbers = [doc.pages[p.page_index].page_number for p in piece]
            lo, hi = _numbers(numbers)
            pid = b.add_parent(
                primary.path,
                "\n\n".join(ptext(p) for p in piece),
                lo,
                hi,
                _fold_locators([p.locator for p in piece]),
            )
            drafts: list[_Draft] = []
            i = 0
            while i < len(piece):  # runs of paragraphs on the same page entry
                j = i
                while j < len(piece) and (piece[j].page_index, piece[j].run) == (
                    piece[i].page_index,
                    piece[i].run,
                ):
                    j += 1
                run = piece[i:j]
                page = doc.pages[run[0].page_index]
                for pc in _split_run(page.text, [(p.start, p.end) for p in run]):
                    touched = [p.locator for p in run if p.start < pc.end and p.end > pc.start]
                    drafts.append(
                        _Draft(
                            text=page.text[pc.start : pc.end],
                            page_number=page.page_number,
                            char_start=pc.start,
                            char_end=pc.end,
                            chunk_type=ChunkType.TEXT,
                            locator=_fold_locators(touched or [run[0].locator]),
                            block_ids=[
                                b.block_id
                                for b in page.blocks
                                if not b.skip_for_text
                                and b.char_start < pc.end
                                and b.char_end > pc.start
                            ],
                            split_reason=pc.split_reason,
                            source=TextSource(run[0].page_index, pc.start, pc.end),
                        )
                    )
                i = j
            b.add_children(pid, primary.path, header, drafts)


def _table_parents(b: _Builder, doc: EnrichedDocument) -> None:
    for table in doc.tables:
        groups = _table_groups(doc, table)
        if not groups:
            continue
        if table.heading_path:
            path = tuple(table.heading_path)
        elif table.page_index is not None:
            path = (_synthetic_label(doc.pages[table.page_index]),)
        else:
            path = (f"Table {table.table_id}",)
        caption = table.caption.strip() if table.caption else None
        header = _header(doc.title, path, caption)

        # Parent pieces: consecutive row groups up to PARENT_MAX_TOKENS.
        pieces: list[list[list[list[str]]]] = []
        cur: list[list[list[str]]] = []
        cur_tokens = 0
        for g in groups:
            t = count_tokens(render_table([], g))
            if cur and cur_tokens + t > PARENT_MAX_TOKENS:
                pieces.append(cur)
                cur, cur_tokens = [], 0
            cur.append(g)
            cur_tokens += t
        pieces.append(cur)

        ids = set(table.table_ids or [table.table_id])
        block_ids = [b.block_id for page in doc.pages for b in page.blocks if b.table_id in ids]
        spans = _group_pages(table, groups)  # (first page, last page) per row group
        g_index = 0
        row_index = 0  # first row of the next group, in the (possibly merged) table
        for piece in pieces:
            rows = [r for g in piece for r in g]
            body = render_table(table.header_row, rows)
            parent_text = f"{caption}\n{body}" if caption else body
            piece_spans = spans[g_index : g_index + len(piece)]
            g_index += len(piece)
            first = min((s[0] for s in piece_spans if s[0] is not None), default=None)
            last = max((s[1] for s in piece_spans if s[1] is not None), default=None)
            pid = b.add_parent(path, parent_text, first, last, table.locator)
            drafts = []
            for g, span in zip(piece, piece_spans, strict=True):
                drafts.append(
                    _Draft(
                        text=render_table(table.header_row, g),
                        page_number=span[0],
                        page_end=span[1],
                        char_start=None,  # rendered text: see the chunk's ChunkOrigin
                        char_end=None,
                        chunk_type=ChunkType.TABLE,
                        locator=table.locator,
                        block_ids=block_ids,
                        source=TableSource(table, row_index, len(g)),
                    )
                )
                row_index += len(g)
            b.add_children(pid, path, header, drafts)


def _check_invariants(
    doc: EnrichedDocument, parents: list[ParentChunk], children: list[ChildChunk]
) -> None:
    parent_ids = {p.parent_id for p in parents}
    seen: set[str] = set()
    problem = None
    for c in children:
        if not c.text.strip():
            problem = "empty chunk"
        elif c.token_count > CHILD_MAX_TOKENS:
            problem = f"chunk {c.chunk_id} has {c.token_count} tokens"
        elif c.parent_id not in parent_ids:
            problem = f"chunk {c.chunk_id} has unknown parent"
        elif c.chunk_id in seen:
            problem = f"duplicate chunk_id {c.chunk_id}"
        elif not c.metadata.source_block_ids:
            problem = f"chunk {c.chunk_id} has no source block id"
        seen.add(c.chunk_id)
        if problem:
            break
    if problem:
        raise_b(
            ErrorCode.B_CHUNK_INVARIANT,
            problem,
            stage=STAGE,
            document_id=doc.document_id,
            document_version=doc.document_version,
        )


def chunk_sources(
    doc: EnrichedDocument,
) -> tuple[list[ParentChunk], list[ChildChunk], dict[str, Source]]:
    """`chunk` plus where each child was taken from (input of `build_origins`)."""
    builder = _Builder(doc)
    _text_parents(builder, doc, _merge_tiny(_build_bodies(doc)))
    _table_parents(builder, doc)
    _check_invariants(doc, builder.parents, builder.children)
    return builder.parents, builder.children, builder.sources


def chunk(doc: EnrichedDocument) -> tuple[list[ParentChunk], list[ChildChunk]]:
    parents, children, _ = chunk_sources(doc)
    return parents, children


def chunk_with_origins(
    doc: EnrichedDocument,
) -> tuple[list[ParentChunk], list[ChildChunk], list[ChunkOrigin]]:
    parents, children, sources = chunk_sources(doc)
    return parents, children, build_origins(doc, children, sources)
