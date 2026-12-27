# Component C — Pre-Merge Implementation Spec (Updated)

> **Branch inspected:** `origin/component_C` (`5c4755a`)  
> **Merge-base with `origin/main`:** **NONE — UNRELATED GIT HISTORY (`P0-02`)**  
> **Directory:** `c_retrieval/` *(repo root)*

---

## 1. What Improved on `origin/component_C`
Component C already implemented several key alignment fixes:
- `page_number: int | None` (never fabricated as `1` in `b_adapter.py`).
- `block_id: str | None` and `location: dict | None` added to `c_retrieval/contract.py` (`LOCATION_KINDS = {"page", "lines", "paragraphs", "rows", "html_element"}`).
- Strict finite, non-boolean score & rank checks in `contract.py` and `b_adapter.py`.
- Added `tests/test_component_a_alignment.py` and `tests/test_cross_component_contracts.py`.

## 2. Integration Problems Remaining for Component C
- **P0-01 (Principal vocabulary mismatch):** C's `AccessFilter(tenant_id, subjects)` passes bare subject strings; B's `SearchContext.principals` requires `^(group|user|role):\S(.*\S)?$`.
- **P0-02 (Unrelated Git history & root files):** Still has no common ancestor with `origin/main` (`8e9ffe4`) and sits at repo root.
- **P0-05 (B facade mismatch in `b_adapter.py`):** C assumes `keyword_search(query, filt, top_k)` returning `(chunk_id, score)` tuples and `Chunk` with `page_number`/`location`. B's real facade (`component_b/facade/search.py`) expects `SearchRequest(context=SearchContext(...), ...)` and returns `SearchResponse` with `ChunkRecord` (`page_start`/`page_end`, `locator`, `generation_id`, `ChunkOrigin`).
- **P1-06 (Missing envelope/item metadata):** Add `trace_id`, `permission_scope_hash`, `generation_id`, and `exact_digest` to `RetrievalResultSet` (**SC-03**).
- **P1-07 (`get_parent` / `get_origins` pass-through):** Optional hook so D Stage 3 and E citation verification can fetch parent chunks/origins via B.
- **P2-01..04:** Duplicate `Identity`, internal uppercase vs wire lowercase `strategy`, promoting `PROPOSED_*` fields, and repo-root layout (`OD-05`).

## 3. Required Implementation Changes

| Change ID | Priority | File | Required Behaviour |
| :--- | :--- | :--- | :--- |
| **C-01** | P0 | Git branch | Re-parent `origin/component_C` onto `origin/main` (`8e9ffe4`) and resolve root `.gitignore`/`README.md` (**OD-05**). |
| **C-02** | P0 | `c_retrieval/adapters/b_adapter.py` | Implement adapter wrapping B's real `component_b/facade/search.py` (`SearchContext`, `SearchRequest`, `SearchResponse`, `ChunkRecord`: map `page_start` → `page_number`, `locator` → `location`, `metadata.source_block_ids[0]` → `block_id`, carry `generation_id` and `exact_digest`). |
| **C-03** | P0 | `c_retrieval/adapters/b_adapter.py` / `security.py` | Pass canonical prefixed `principals` (`group:*`, `user:*`, `role:*`) to B per **OD-01**. |
| **C-04** | P1 | `c_retrieval/models.py`, `pipeline.py`, `contract.py` | Add `schema_version="shared.retrieval_result.v1"`, `trace_id`, `permission_scope_hash`, and optional `generation_id`, `exact_digest`, `page_start`/`page_end` (**SC-03**). |

## 4. Verification
```powershell
python -m pytest -q
```
Add adapter contract tests validating `ComponentBAdapter` against B's real fixtures in `contracts/fixtures/b_facade/v1/*.json`.

## 5. Explicit Restrictions
Do **not** modify `component_a/`, `component_b/`, `component_d/`, or `component_e/`.
