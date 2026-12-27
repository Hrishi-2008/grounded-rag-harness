# Component B — Pre-Merge Implementation Spec (Updated — Real Implementation Inspected)

> **Branches inspected:** `origin/b/integration-fixes` (`abe24f4`, extends `origin/component-B` `8027e0f`, merge-base `230378d`)  
> **Directory:** `component_b/` *(note: branch also bundles an outdated `component_a/` v1.0 copy!)*  
> **Status:** Complete Postgres/pgvector indexing, embedding rollover, `ChunkOrigin` spans/digests, lifecycle, and permission-aware search/lookup facade.

---

## 1. Component Overview
Component B is **now implemented** and covers:
- A → B adapter (`component_b/adapters/component_a.py`) and enrichment (`component_b/metadata/`).
- Structure-aware chunking + exact `ChunkOrigin` (`component_b/chunker/{chunker,origin}.py`, `component_b/contracts/origin.py`).
- Embedding + zero-downtime rollover (`component_b/embedder/`, `component_b/generation.py`).
- Postgres + pgvector storage (`component_b/store/migrations/001..009*.sql`, transactional writer).
- Permission-aware read facade (`component_b/facade/search.py`): `keyword_search`, `vector_search`, `get_chunks`, `get_parent`, `get_neighbors`, `get_origins`, `lookup_by_revision`, `health`.
- Exported schemas & fixtures: `contracts/schemas/*.schema.json`, `contracts/fixtures/{b_facade,b_origin}/v1/`.

## 2. Actual Contracts Produced
- **`component-b.search.v1`** (`component_b/contracts/search.py`):
  - `SearchContext(tenant_id, principals: list[str], request_id, deadline_ms, trace_id)` — **enforces `PRINCIPAL_PATTERN = r"^(group|user|role):\S(.*\S)?$"`**!
  - `SearchResponse(schema_version, request_id, search_type, index_version, results=[SearchResult(rank, score, chunk: ChunkRecord)], returned, filtered_out_by_acl=None, took_ms, status, error)`.
- **`component-b.lookup.v1`**: `LookupRequest` → `RevisionLookupResponse` returning `LookupItem(document_id, document_version, generation_id, chunks=[LookupChunk(chunk, origin)])`.
- **`ChunkRecord`** (`component_b/contracts/chunks.py`): `chunk_id`, `parent_id`, `document_id`, `document_version`, `tenant_id`, `text`, `context_header`, `chunk_type`, `section_path`, `page_start`, `page_end`, `locator`, `char_start`, `char_end`, `ordinal`, `token_count`, `text_hash`, `metadata` (`ChunkMetadata` with `access_control`, `acl_version`, `trace_id`, `source_block_ids`), `generation_id`, `status`, `is_latest`, `embedding_version`.
- **`ChunkOrigin`** (`component_b/contracts/origin.py`): `exact_digest` (SHA-256 of stored UTF-8 text), `text_hash`, `source_block_ids`, contiguous `segments`, `page_start`/`page_end`, `heading_path`.

## 3. Integration Problems Affecting Component B
- **P0-01 (Principal vocabulary mismatch):** B strictly requires `group:*` / `user:*` / `role:*` prefixes (`PRINCIPAL_PATTERN`), while A/C/E currently use bare strings. Keep B's strict check **only** once **OD-01** aligns upstream producers/callers!
- **P0-03 (Stale `component_a/` v1.0 bundled on B's branch):** `origin/b/integration-fixes` contains `component_a/` at `8de33b3` (v1.0). Merging directly into `main` will conflict with `origin/Component-A` v1.1 (`ccba63f`).
- **P0-04 (A v1.1 `Delivery` not yet wired):** `component_b/contracts/document.py` explicitly notes `representation_id: str | None = None ("until A sends a descriptor")`. B needs an adapter consuming `component-a.delivery/1` (`Representation` + `NormalizedDocument`) and emitting `component-a.receipt/1`.
- **P0-05 (C `b_adapter.py` mismatch):** C needs updating to wrap B's actual `facade/search.py` signatures (keep B's facade authoritative under **SC-02**).
- **P1-05 (`tenant_id` casing):** Align with **OD-02**.
- **P1-07 (Parent/origin/lookup wiring):** Coordinate with C/D/E to expose `get_parent`, `get_origins`, and `lookup_by_revision` cleanly.

## 4. Required Implementation Changes

| Change ID | Priority | File | Required Behaviour |
| :--- | :--- | :--- | :--- |
| **B-01** | P0 | Branch `b/integration-fixes` (`component_a/`) | Remove the stale bundled `component_a/` v1.0 copy after `origin/Component-A` v1.1 is merged to `main` (**OD-03**). |
| **B-02** | P0 | `component_b/adapters/component_a.py`, `contracts/document.py` | Accept A v1.1 `component-a.delivery/1` (`Representation` + `NormalizedDocument`), populate `Generation.representation_id`, and emit `component-a.receipt/1` (**SC-01**). |
| **B-03** | P0 | `component_b/metadata/enrich.py` | Map A's `access_context` to canonical `group:*`/`user:*`/`role:*` principals per **OD-01** (fail closed if empty). |
| **B-04** | P1 | `contracts/fixtures/b_facade/v1/` | Confirm golden fixtures cover `page_start=None` non-PDF records and match updated **OD-01** / **OD-02** values. |

## 5. Verification
Run in Component B's `uv` / Postgres+pgvector environment:
```powershell
uv run pytest tests/test_chunker.py tests/test_contracts.py tests/test_origins.py tests/test_public_contract.py tests/test_generations.py tests/test_facade.py
```

## 6. Explicit Restrictions
Do **not** modify `component_a/` (drop the stale copy instead), `c_retrieval/`, `component_d/`, or `component_e/`.
