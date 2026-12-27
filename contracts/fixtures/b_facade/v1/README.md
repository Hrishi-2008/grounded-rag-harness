# Component B facade fixtures, v1

Golden requests and responses of `component_b.facade`, recorded from real calls against Postgres.
Consumers: Component C's adapter and the platform registry adapter used by D and E.

- Regenerate: `python scripts/make_facade_fixtures.py` (needs `docker compose up -d --wait`).
  `tests/test_public_contract.py` fails when a file no longer matches the live facade.
- Each file has `description`, `call`, `request`, `response` or `error`, and `schemas`, naming the
  file in `contracts/schemas/` for each part (`["ChunkRecord"]` means a list).
- `request` mirrors the call's arguments. `filters` and `k` omitted mean the defaults.
- `request_id` is `unknown` and `index_version` starts `unknown` where there was nothing to read
  them from. `gen:` in `index_version` changes with the generations answered.
- **Not real values:** `took_ms` is always 0, floats are rounded to 4 decimals, and vectors and
  vector scores come from a fake deterministic model. BM25 scores are real for this 3-document
  corpus. Do not set thresholds from any of them.
- Errors are **raised** as `component_b.errors.BException`; the `error` object is its `.error`
  (`BError`). The facade never returns a `SearchResponse` with `status: "error"` today.

## Files

| File | Call | Shows |
| --- | --- | --- |
| `keyword_search.json` | `keyword_search` | BM25 results |
| `vector_search.json` | `vector_search` | PDF chunks with pages; DOCX chunk with null page and a locator; table chunks with null offsets |
| `vector_search_text.json` | `vector_search_text` | search from text, one version reading |
| `embed_query_versioned.json` | `embed_query_versioned` | `{vector, embedding_version}` (vector cut to 4 numbers) |
| `empty_result.json` | `keyword_search` | `status: "ok"`, `results: []` |
| `get_chunks.json` | `get_chunks` | request order; unknown id absent |
| `get_origins.json` | `get_origins` | source maps of the same ids |
| `get_parent.json` | `get_parent` | parent section; null if any chunk of it is hidden from the caller |
| `get_neighbors.json` | `get_neighbors` | neighbouring chunk |
| `lookup_by_revision.json` | `lookup_by_revision` | record + origin; a forbidden item is absent |
| `lookup_by_revision_denied.json` | `lookup_by_revision` | `items: []` |
| `error_context_required.json` | any | `B_CONTEXT_REQUIRED`, `request_id` null |
| `error_invalid_request.json` | search | `B_INVALID_REQUEST` (permission filter) |
| `error_invalid_principals.json` | any | `B_INVALID_REQUEST` (un-prefixed principal) |
| `error_timeout.json` | any | `B_TIMEOUT`, `retryable: true` |
| `error_embedding_version_mismatch.json` | `vector_search` | `B_EMBEDDING_VERSION_MISMATCH`, `retryable: true` |
| `error_backend_unavailable.json` | any | `B_BACKEND_UNAVAILABLE`, `retryable: true` |

## C -> B (blueprint interface rows)

| Blueprint row | Answered by | Field | What C does |
| --- | --- | --- | --- |
| `query, filt, k` -> `ctx, text, k` | `keyword_search.json` | `request.context`, `request.query_text`, `request.k`; `request.filters` in `error_invalid_request.json` | build a `SearchContext` first; filters only narrow |
| `query` -> `query_vector` | `vector_search_text.json`, `embed_query_versioned.json`, `vector_search.json` | `request.query_text`; or `response.vector` -> `request.query_vector` | call `vector_search_text`, or `embed_query_versioned` then `vector_search` |
| `embedding_version` (absent in C) | `vector_search.json`, `error_embedding_version_mismatch.json` | `request.embedding_version`, `response.embedding_version`, `response.index_version`, `error.retryable` | pass back the version that came with the vector; on a mismatch embed again, or use `vector_search_text` |
| `ids, filt` -> `ctx, ids` | `get_chunks.json` | `request.context`, `request.chunk_ids`, `request.include_superseded` | hydration takes no search filters |
| filter principals -> `principals` | every file; `error_invalid_principals.json` | `request.context.principals` | send `group:<name>`, `user:<name>`, `role:<name>`; B adds no prefix |
| remaining budget -> `deadline_ms` | `error_timeout.json` | `request.context.deadline_ms` | positive integer milliseconds left for this call; B recomputes it before each query and never answers late |
| `top_k` -> `k` | `keyword_search.json` | `request.k` | 1..200, else `B_INVALID_REQUEST` |

## B -> C (blueprint interface rows)

| Blueprint row | Answered by | Field | What C does |
| --- | --- | --- | --- |
| `results` -> hits | `vector_search.json`, `empty_result.json` | `response.schema_version`, `response.status`, `response.results[]` | check status, then unwrap `results[].chunk` |
| `chunk.chunk_id` | `keyword_search.json` | `response.results[].chunk.chunk_id` (with `rank`, `score`) | fuse by rank, not score |
| `metadata.access_control` | `vector_search.json` | `results[].chunk.metadata.access_control` | read it nested |
| `source_block_ids` -> `block_id` | `vector_search.json`, `get_origins.json` | `results[].chunk.metadata.source_block_ids`; `source_block_ids`, `segments[].block_id` | keep the whole list |
| `page_start/end` -> `page_number` | `vector_search.json` | `results[].chunk.page_start`, `page_end` (both null outside PDF) | keep the range |
| `locator` -> `location` | `vector_search.json` | `results[].chunk.locator` (`kind`, `start`, `end`, `ref`, `page_label`) | map per `kind` |
| metadata dates | `vector_search.json` | `results[].chunk.metadata.effective_date` (`YYYY-MM-DD`) | keep the ISO string |
| `BError.retryable` | `error_*.json` | `error.error_code`, `error.retryable`, `error.message`, `error.stage`, `error.request_id`, `error.index_version`, `error.took_ms` | retry only when true (a mismatch: re-embed first) |

## B <-> D / E, through the platform registry

| Blueprint row | Answered by | Field | What the platform does |
| --- | --- | --- | --- |
| B -> D search metadata -> source registry | `lookup_by_revision.json` | `response.items[].chunks[].chunk` and `.origin` | inject a lookup bound to the caller |
| D -> B source lookup -> `context + ids` | `lookup_by_revision.json`, `lookup_by_revision_denied.json` | `request.context`, `request.items[]` (`document_id`, `document_version`, `generation_id`, `chunk_ids`) | an absent item means not available: do not guess why |

`generation_id` is on every `ChunkRecord` (`results[].chunk.generation_id`) and `ChunkOrigin`.
