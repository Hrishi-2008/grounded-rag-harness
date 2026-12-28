# Component B Public Integration Contract (for Component C)

> **Source of truth:** `component_b/facade/search.py`, `component_b/facade/__init__.py`, `component_b/contracts/{search,chunks,origin,errors}.py` on branch `b/integration-fixes`.
>
> Component C must read Component B **only** through `component_b.facade`. Never query PostgreSQL tables directly.

---

## 1. Public Import Paths

```python
from component_b.facade import (
    active_embedding_version,
    check_ready,
    configure,
    embed_query,
    embed_query_versioned,
    get_chunks,
    get_neighbors,
    get_origins,
    get_parent,
    health,
    keyword_search,
    lookup_by_revision,
    vector_search,
    vector_search_text,
)
from component_b.contracts import (
    ChunkOrigin,
    ChunkRecord,
    LookupItem,
    LookupChunk,
    ParentChunk,
    QueryEmbedding,
    Readiness,
    RevisionLookupResponse,
    RevisionRef,
    SearchContext,
    SearchFilters,
    SearchResponse,
    SearchResult,
    HealthStatus,
    BError,
    ErrorCode,
    PRINCIPAL_PATTERN,
)
from component_b.errors import BException
```

---

## 2. `SearchContext` & Canonical Principal Rules

```python
ctx = SearchContext(
    tenant_id="acme",                              # min_length=1, exact match
    principals=["group:all-employees", "user:a"],  # min_length=1, canonical ONLY
    request_id="req-123",                          # min_length=1, echoed in responses/errors
    deadline_ms=1500,                              # strict int > 0
    trace_id="trace-123",                          # optional str | None
)
```

- **Strict schema:** `extra="forbid"` — unknown keys are rejected.
- **Canonical principal pattern:** `r"^(group|user|role):\S(.*\S)?$"` (`PRINCIPAL_PATTERN`).
  - `_require_context()` in `component_b/facade/search.py` rejects any bare principal (e.g. `"all-employees"` or `"hr"`) with `ErrorCode.B_INVALID_REQUEST`. B never guesses or adds prefixes at search time.
  - Missing `SearchContext`, blank `tenant_id`, missing `request_id`, or non-positive / non-int `deadline_ms` raises `ErrorCode.B_CONTEXT_REQUIRED`.
- **Deadline behavior:** `ctx.deadline_ms` covers the entire call. Remaining time is recomputed before each query and before returning. Expiry raises `BException` with `ErrorCode.B_TIMEOUT` (never a late result).

---

## 3. Search Function Signatures

### Keyword Search (BM25)
```python
keyword_search(
    ctx: SearchContext,
    query_text: str,
    k: int = 30,
    filters: SearchFilters | Mapping[str, Any] | None = None,
) -> SearchResponse
```

### Vector Search (Text Input — recommended for C)
```python
vector_search_text(
    ctx: SearchContext,
    query_text: str,
    k: int = 30,
    filters: SearchFilters | Mapping[str, Any] | None = None,
    *,
    model=None,
) -> SearchResponse
```
Embeds `query_text` with the active embedding version read once atomically and queries that version's vectors.

### Vector Search (Pre-Embedded Vector)
```python
vector_search(
    ctx: SearchContext,
    query_vector: Sequence[float],
    k: int = 30,
    filters: SearchFilters | Mapping[str, Any] | None = None,
    *,
    embedding_version: str | None = None,
) -> SearchResponse
```

### `SearchFilters`
Only narrows results (cannot override tenant or ACL):
- `doc_type: list[str] | None = None`
- `trust_level: list[TrustLevel] | None = None`
- `effective_on: date | None = None`
- `include_superseded: bool = False`
- Unknown keys (e.g. `access_control`, `tenant_id`, `status`) are rejected (`extra="forbid"`).

---

## 4. `SearchResponse` & `SearchResult`

- **`SearchResponse` (`schema_version="component-b.search.v1"`):**
  - `request_id: str`
  - `search_type: SearchType`
  - `index_version: str` (`"<embedding_version>|bm25-v1|gen:<digest>"`)
  - `embedding_version: str`
  - `results: list[SearchResult]`
  - `returned: int` (`>= 0`)
  - `filtered_out_by_acl: None` (always `null` — never leaks existence counts)
  - `took_ms: int` (`>= 0`)
  - `status: Literal["ok", "error"]`
  - `error: BError | None`
- **`SearchResult`:**
  - `rank: int` (`>= 1`)
  - `score: float`
  - `chunk: ChunkRecord`

B **never fuses** keyword and vector results; Component C performs Reciprocal Rank Fusion (RRF).

---

## 5. `ChunkRecord` Structure & ACL Location

`ChunkRecord` extends `ChildChunk` and **never carries the embedding vector**:
- Identity & version: `chunk_id`, `parent_id`, `document_id`, `document_version`, `tenant_id`, `generation_id`, `status`, `is_latest`, `embedding_version`, `chunker_version`
- Text & structure: `text`, `context_header`, `chunk_type`, `section_path`, `ordinal`, `token_count`, `text_hash`, `split_reason`, `duplicate_of`
- Location: `page_start: int | None`, `page_end: int | None`, `locator: Locator | None`, `char_start: int | None`, `char_end: int | None`
  - Note: For non-PDFs, `page_start`/`page_end` are `None` and `locator` carries A's position.
  - Note: For `TABLE` chunks, `char_start`/`char_end` are `None`; use `ChunkOrigin`.
- **ACL & Metadata location:** `record.metadata` (`ChunkMetadata`):
  - `access_control: list[str]` (NOT top-level on `ChunkRecord`!)
  - `acl_version: int` (`>= 1`)
  - `trace_id: str`
  - `source_block_ids: list[str]`
  - `doc_type`, `title`, `trust_level`, `effective_date`, `owner_department`

---

## 6. Lookup APIs

### `get_chunks`
```python
get_chunks(
    ctx: SearchContext,
    chunk_ids: Sequence[str],
    *,
    include_superseded: bool = False,
) -> list[ChunkRecord]
```
Returns readable chunks in requested order (max 200 IDs). Unknown and forbidden IDs are silently absent.

### `get_origins`
```python
get_origins(
    ctx: SearchContext,
    chunk_ids: Sequence[str],
    *,
    include_superseded: bool = False,
) -> list[ChunkOrigin]
```
Returns exact source maps (`schema_version="component-b.chunk-origin.v1"`):
- `chunk_id`, `generation_id`, `representation_id: str | None`
- `exact_digest: str` (`sha256:` of exact stored UTF-8 chunk text — **distinct from A's `protected_digest`**)
- `text_hash: str` (`sha256:` of normalized whitespace-collapsed text)
- `source_block_ids: list[str]`
- `segments: list[TextSegment | CellSegment | RenderedSegment]` (contiguous Unicode code-point intervals)
- `page_start`, `page_end`, `heading_path`

### `get_parent`
```python
get_parent(
    ctx: SearchContext,
    chunk_id: str,
    *,
    include_superseded: bool = False,
) -> ParentChunk | None
```
Returns parent section text **only if** the requested child AND **every other chunk** in that section are visible to the caller's tenant and ACL. Otherwise returns `None` (never truncates or leaks partial text).

### `lookup_by_revision`
```python
lookup_by_revision(
    ctx: SearchContext,
    items: Sequence[RevisionRef | Mapping[str, Any] | tuple],
    *,
    include_superseded: bool = False,
) -> RevisionLookupResponse
```
Returns `ChunkRecord` + `ChunkOrigin` pairs for exact `(document_id, document_version, generation_id)` revisions under the same permission filter.

---

## 7. Error Model

Errors leave the facade as `BException` wrapping `BError`:
- `error_code: ErrorCode`
- `message: str` (never contains document or query text)
- `retryable: bool`
- `stage: str`
- `request_id: str | None`
- `index_version: str | None`
- `took_ms: int | None`
- `document_id`, `document_version`, `resulting_state`

---

## 8. Minimal Working Usage Example (C Adapter Pattern)

```python
from component_b import facade
from component_b.contracts import SearchContext

ctx = SearchContext(
    tenant_id="acme",
    principals=["group:all-employees"],
    request_id="req-001",
    deadline_ms=1500,
    trace_id="trace-001",
)

kw = facade.keyword_search(ctx, "annual leave", k=20)
vec = facade.vector_search_text(ctx, "annual leave", k=20)

chunk_ids = list({r.chunk.chunk_id for r in (*kw.results, *vec.results)})
chunks = {c.chunk_id: c for c in facade.get_chunks(ctx, chunk_ids)}
origins = {o.chunk_id: o for o in facade.get_origins(ctx, chunk_ids)}
parent = facade.get_parent(ctx, chunk_ids[0]) if chunk_ids else None
```
