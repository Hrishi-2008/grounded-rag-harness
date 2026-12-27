# Overall Pre-Merge Repository Audit (Updated with Component B)

> **Inspection date:** 2026-12-27 (post `git fetch --all --prune`)  
> **Mode:** Read-only inspection (no branches switched, no source code modified, no merges performed).

---

## 1. Branch & Component Inventory

| Component | Branch | Commit | Merge-base with `origin/main` | Main Directory | Important Source Files | Tests | Inspection Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Main** | `origin/main` *(local `main` is behind by 2 commits)* | `8e9ffe4` | Self | Root | `.gitignore`, `README.md`, `Team_Coordination` docs | None | Inspected |
| **A** | `origin/Component-A` | `ccba63f` | `4fc20b9` | `component_a/` | `app/pipeline.py`, `app/handoff.py`, `app/parsers/ocr.py`, `app/schemas/{input,output,errors,companion}.py`, `contracts/a_contract.py` | `component_a/tests/*` (not executed here; requires Python 3.11 + OCR/NLP deps) | **Inspected (git show)** |
| **B** | `origin/b/integration-fixes` *(extends `origin/component-B` `8027e0f`)* | `abe24f4` | `230378d` | `component_b/` *(also contains stale `component_a/` v1.0!)* | `adapters/component_a.py`, `chunker/origin.py`, `contracts/{search,chunks,document,origin}.py`, `facade/search.py`, `generation.py`, `lifecycle/manager.py`, `store/migrations/001..009*.sql` | `tests/test_{chunker,contracts,facade,failures_and_versions,generations,origins,public_contract,store}.py` (not executed here; requires Postgres/pgvector/uv env) | **Inspected (git show)** |
| **C** | `origin/component_C` | `5c4755a` | **NONE (unrelated history!)** | `c_retrieval/` *(repo root)* | `pipeline.py`, `models.py`, `contract.py`, `kb.py`, `adapters/b_adapter.py`, `http_app.py`, `fusion.py`, `refinement.py` | `tests/test_*.py` incl. `test_component_a_alignment.py` & `test_cross_component_contracts.py` (not executed here) | **Inspected (git show)** |
| **D** | `Component-D` (`origin/Component-D`) | `8529dbd` | `4fc20b9` | `component_d/` | `pipeline.py`, `contracts.py`, `adapters.py`, `config.py`, `integration_contract.py`, `stages/stage1..8*.py`, `optimization/{control,runtime}.py` | `component_d/tests/*` (**357 passed, 6 warnings in 4.88s — verified live**) | **Inspected & tested live** |
| **E** | `origin/Component-E` | `a2425d6` | `4fc20b9` | `component_e/` | `contracts.py`, `controller.py`, `retrieval.py`, `assessment.py`, `grounding.py`, `sources.py`, `publication.py`, `runtime.py`, `service.py`, `store.py` | `component_e/tests/*` (not executed here) | **Inspected (git show)** |

---

## 2. Project Maturity Overview
**All five components are now implemented and substantially more mature than before!**
- **A v1.1** added OCR (Phase 5) and companion handoff records (`Representation`, `Delivery`, `IntakeNotice`, `Receipt`).
- **B (`b/integration-fixes`)** is a full Postgres/pgvector indexing & facade subsystem with embedding rollover (`generation.py`), `ChunkOrigin` exact spans/digests, JSON Schemas, and golden fixtures.
- **C (`component_C`)** already aligned `page_number: int | None`, `block_id`, and `location` with A v1.0.
- **D (`Component-D`)** has a complete 8-stage pipeline, optimization runtime, exported JSON Schemas, and **357 passing tests**.
- **E (`Component-E`)** now has real in-process adapters (`ComponentC` in `retrieval.py`, `MappedAssessor`/`EvidenceMap` in `assessment.py`), grounding, runtime, and HTTP service delivery!

---

## 3. Confirmed Problems Summary

**Total confirmed problems: 6 P0, 7 P1, 4 P2 (17 total).**

### P0 — Blocks Safe or Functional Integration (6)

| Problem ID | Affected | Exact Location | Current Behaviour | Required Correction |
| :--- | :--- | :--- | :--- | :--- |
| **P0-01** | A, B, C, E | B `component_b/contracts/search.py` (`PRINCIPAL_PATTERN`) | B strictly requires `^(group\|user\|role):\S(.*\S)?$`; A/C/E use bare strings (`"hr"`, `"staff"`, `"all-employees"`) | Approve **OD-01** and standardize canonical principal format across all components |
| **P0-02** | C (repo) | `origin/component_C` (`5c4755a`) | Unrelated Git history (no common ancestor with `origin/main`); lives at repo root | Re-parent C onto `origin/main` cleanly; restore root `.gitignore`/`README.md` (**OD-05**) |
| **P0-03** | A, B (Git) | `origin/b/integration-fixes` (`abe24f4`) vs `origin/Component-A` (`ccba63f`) | B's branch bundles an outdated copy of `component_a/` at **v1.0** (`8de33b3`), while A is at **v1.1.0** | Remove stale `component_a/` copy from B before merging; keep `origin/Component-A` authoritative (**OD-03**) |
| **P0-04** | A, B | A `app/schemas/companion.py`, B `contracts/document.py` | A v1.1 sends `component-a.delivery/1` (`Representation` + `NormalizedDocument`); B expects `(NormalizedDocument, IngestionManifest)` with `representation_id=None` | Update B's adapter to accept A v1.1 `Delivery` and store `representation_id` (**SC-01**) |
| **P0-05** | B, C | B `facade/search.py` & `contracts/search.py`, C `adapters/b_adapter.py` | B expects `SearchContext(principals)` and returns `SearchResponse` with `ChunkRecord` (`page_start`/`page_end`, `locator`, `generation_id`); C expects `filter={"tenant_id","subjects"}` and `page_number`/`location` | Update C's `b_adapter.py` to wrap B's actual facade (**SC-02**) |
| **P0-06** | D, E | D `integration_contract.py`, E `component_e/assessment.py` | E requires trusted `EvidenceMap` sidecar (`representation_id`, `binding`, `required_terms`, `authoritative`, `complete`) for every `"sufficient"` assessment | Agree & implement `EvidenceMap` contract between D and E (**SC-04**, **OD-06**) |

### P1 — Important for Reliable Integration (7)

| Problem ID | Affected | Exact Location | Current Behaviour | Required Correction |
| :--- | :--- | :--- | :--- | :--- |
| **P1-01** | C, D | C `contract.py`, D `integration_contract.py` (`CResultItem`) | C emits `page_number: int \| None`, `block_id`, `location`; D `CResultItem` requires `page_number: int` and forbids extra keys | Update D `CResultItem` to match SC-03 |
| **P1-02** | C, D, E | E `retrieval.py` (fixed!), D `integration_contract.py` (`RetrievalSnapshot`) | E now maps initial=`None` and retries=`attempt - 1`; D `RetrievalSnapshot.attempt` enforces `ge=1` | Allow `attempt >= 0` in D `RetrievalSnapshot` (**SC-07**) |
| **P1-03** | A (env) | `component_a/pyproject.toml` (`>=3.11,<3.12`) | Excludes current `.venv` Python `3.12.10` | Resolve **OD-04** (standardize on 3.11 or relax A to `<3.13`) |
| **P1-04** | C, E | E `component_e/retrieval.py` | `len(set(refs)) != len(refs)` rejects duplicate `chunk_id`s across versions | Key uniqueness on `(document_id, document_version, chunk_id)` |
| **P1-05** | A, B, C, E | Sample `tenant_id` values | A uses `"TENANT_ACME"`, C/E use `"acme"` | Resolve **OD-02** canonical casing |
| **P1-06** | C, D | C `pipeline.py` & `models.py` | `trace_id`, `permission_scope_hash`, `generation_id`, and `exact_digest` omitted from `RetrievalResultSet` | Add to SC-03 |
| **P1-07** | B, C, D, E | B `facade/search.py`, C `pipeline.py` | B offers `get_parent`, `get_neighbors`, `get_origins`, `lookup_by_revision`; C only calls `get_chunks` | Wire `get_parent` (D Stage 3) and `lookup_by_revision` (E `sources.py`) |

### P2 — Deferrable Improvements (4)
- **P2-01:** Duplicate `Identity` dataclasses in C and E.
- **P2-02:** C's internal uppercase `strategy` vs wire lowercase.
- **P2-03:** Formal sign-off on `PROPOSED_*` fields in C's `contract.py`.
- **P2-04:** C lives at repo root rather than `component_c/`.

---

## 4. Overall Readiness Assessment
**Status: READY FOR TARGETED PRE-MERGE ALIGNMENT (no longer missing Component B!).**  
The architecture is now complete end-to-end across all five components. Merging should wait until **P0-01 through P0-06** (especially the principal prefix mismatch, B's stale `component_a/` copy, C's unrelated Git history, and D↔E `EvidenceMap`) are resolved.

## 5. Inspection Limitations
- Only Component D's test suite was executed live (`357 passed, 6 warnings in 4.88s`).
- Tests for A (Python 3.11 + OCR/NLP), B (Postgres + pgvector), C, and E were not executed from remote refs because we did not switch branches or install external services.
