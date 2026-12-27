# Master Integration Contracts and Architecture

> **Status:** PROPOSED — Pending joint approval by all five component owners and project coordinator.  
> **Repository:** `grounded-rag-harness`  
> **Inspection date:** 2026-12-27 (re-executed after `git fetch --all --prune` brought in Component B, A v1.1, aligned C, and E PR #9)  
> **Scope:** Read-only audit and contract design. No application code was modified.

---

## 1. Overall Architecture (All Five Components Present)

| Component | Branch | Commit | Merge-base with `origin/main` | Package Path | Role |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **A** | `origin/Component-A` | `ccba63f` | `4fc20b9` | `component_a/` | Intake, YARA-X scan, 5 parsers + OCR (Phase 5), redaction, versioning, v1.1 companion handoff (`Representation`, `Delivery`, `IntakeNotice`, `Receipt`) |
| **B** | `origin/b/integration-fixes` *(ahead of `origin/component-B` `8027e0f`)* | `abe24f4` | `230378d` | `component_b/` *(also bundles outdated `component_a/` v1.0!)* | Chunking + `ChunkOrigin`, embedding + rollover (`generation.py`), Postgres/pgvector migrations `001`–`009`, lifecycle, permission-aware search/lookup facade |
| **C** | `origin/component_C` | `5c4755a` | **NONE (unrelated history!)** | `c_retrieval/` *(repo root)* | Query validation, deterministic classification, planning, permission filter, concurrent hybrid search, RRF fusion, stateless bounded refinement, zero-text tracing |
| **D** | `Component-D` (`origin/Component-D`) | `8529dbd` | `4fc20b9` | `component_d/` | 8-stage evidence assessment, optimization runtime, observability, proposed versioned wire contracts (`integration_contract.py` + `schemas/*.json`) |
| **E** | `origin/Component-E` | `a2425d6` | `4fc20b9` | `component_e/` | SQLite state machine, ledger/cancellation, `ComponentC` adapter (`retrieval.py`), `MappedAssessor`/`EvidenceMap` (`assessment.py`), grounding, runtime/service, gateway, Gemini, source revalidation |

---

## 2. Complete Interaction Diagram

```mermaid
flowchart LR
    Platform["Platform / AuthN Gateway"] -->|"SC-06: Identity + Canonical Principals"| E["Component E (Orchestrator)"]
    Platform -->|"SC-06: Identity"| C["Component C (Retrieval)"]
    Platform -->|"Signed access_context"| A["Component A v1.1 (Ingestion)"]

    A -->|"SC-01: Delivery (Representation + NormalizedDocument)"| B["Component B (Index & Facade)"]
    B -->|"SC-02: SearchResponse / ChunkRecord / ChunkOrigin"| C
    C -->|"SC-03: RetrievalResultSet"| E
    E -->|"SC-07: RefinementRequest"| C
    E -->|"SC-03 + SC-06"| D["Component D (Evidence Assessment)"]
    D -->|"SC-04: AssessmentEnvelope + EvidenceMap"| E
    B -.->|"lookup_by_revision / get_origins / get_parent"| E
    B -.->|"get_parent"| D
```

---

## 3. Connection Matrix

| Producer | Consumer | Current Interface | Current Compatibility | Required Action |
| :--- | :--- | :--- | :--- | :--- |
| **A v1.1** | **B** | `component-a.delivery/1` (`Representation` + `NormalizedDocument` v1.0) | **Partial (P0-03, P0-04)** | B reads v1.1 `Delivery`/`representation_id` instead of only v1.0 + `IngestionManifest`; deduplicate `component_a/` copy on B's branch |
| **B** | **C** | `SearchResponse` / `ChunkRecord` (`page_start`/`page_end`, `locator`, `principals`) vs C `b_adapter.py` (`page_number`, `location`, `subjects`) | **Incompatible (P0-01, P0-05)** | Standardize principal prefixing (OD-01) and update C's `b_adapter.py` to map B's real facade |
| **C** | **D** | `RetrievalResultSet` (`page_number: int\|None`, `block_id`, `location`) vs D `CResultItem` (`page_number: int`, `extra="forbid"`) | **Incompatible (P1-01)** | Update D `CResultItem` to accept nullable `page_number`, `block_id`, `location`, `generation_id`, `content_digest` |
| **C** | **E** | `component_e/retrieval.py` (`ComponentC`) | **Mostly Compatible (P1-04, P1-06)** | Passes full `RetrievalResultSet`; confirm duplicate `chunk_id` handling across versions |
| **E** | **C** | `Refinement(attempt=context.attempt - 1, ...)` | **Compatible (SC-07)** | E already aligns with C (`refinement=None` initial, `attempt=1, 2` retries) |
| **D** | **E** | `component-d.assessment.v1` vs E `MappedAssessor` / `EvidenceMap` | **Incompatible (P0-06)** | D must emit the per-requirement `EvidenceMap` sidecar (or jointly agree SC-04 v2 embedding it) |
| **B** | **E** | `lookup_by_revision` (`component-b.lookup.v1`) + `ChunkOrigin` (`exact_digest`) vs E `sources.py` | **Near-Compatible (P1-07)** | Wire E's `sources.resolve()` to B's `lookup_by_revision` + `ChunkOrigin` (SC-05) |

---

## 4. Master Shared Contract Table

| Contract ID | Producer | Consumer | Current Status | Proposed Version | Required Changes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **SC-01** | A v1.1 | B | A emits `NormalizedDocument` v1.0 + `component-a.delivery/1` | `shared.delivery.v1` | B accepts `Representation.representation_id` & `protected_digest` directly; remove B's stale `component_a/` v1.0 copy |
| **SC-02** | B | C | B exports `component-b.search.v1` & `component-b.lookup.v1` | `component-b.search.v1` (authoritative base) | Align principal format (P0-01); C adapts `b_adapter.py` to `SearchContext`, `SearchResponse`, `ChunkRecord` (`page_start`/`page_end`, `locator`, `generation_id`) |
| **SC-03** | C | D, E | C updated `contract.py` (`page_number: int\|None`, `block_id`, `location`); D `CResultItem` rejects them | `shared.retrieval_result.v1` | D updates `CResultItem` (P1-01); C adds `trace_id`, `permission_scope_hash`, `generation_id`, `exact_digest` (P1-06) |
| **SC-04** | D | E | D emits `component-d.assessment.v1`; E requires `EvidenceMap` sidecar | `shared.assessment_envelope.v1` | Agree & implement `EvidenceMap` fields (`representation_id`, `binding`, `required_terms`, `authoritative`, `complete`) (P0-06) |
| **SC-05** | B → C → D → E | All | B has `ChunkOrigin` (`exact_digest`, `segments`, `source_block_ids`, `page_start`/`page_end`); E has `sources.Citation` | `shared.citation_ref.v1` | Unify citation fields using B's `ChunkOrigin` + A's `Location` (`page_number: int\|None` for non-PDF) |
| **SC-06** | Platform | A, B, C, D, E | B requires `^(group\|user\|role):...`; A/C/E use bare strings | `shared.identity_context.v1` | Canonical principal prefixing (OD-01) + canonical `tenant_id` casing (OD-02) |
| **SC-07** | E | C | E's `retrieval.py` already sends `refinement=None`, then `attempt=1, 2` | `shared.refinement_request.v1` | D aligns `RetrievalSnapshot.attempt >= 0` (P1-02) |

---

## 5. Proposed Shared Contracts (Summary)

### SC-01 — `shared.delivery.v1` (A v1.1 → B)
Adopt A v1.1's `component-a.delivery/1` wrapping `Representation` (`representation_id`, `generation`, `content_hash`, `protected_digest`, `access_digest`, `policy_version`) and `NormalizedDocument` v1.0. B populates `Generation.representation_id` from it.

### SC-02 — `component-b.search.v1` & `component-b.lookup.v1` (B → C / E)
Keep B's existing strict Pydantic facade schemas (`component_b/contracts/search.py`, `chunks.py`, `origin.py`) as the authoritative backend contract. C adapts solely inside `c_retrieval/adapters/b_adapter.py`.

### SC-03 — `shared.retrieval_result.v1` (C → D / E)
Extend C's aligned `contract.py` shape with `schema_version`, `trace_id`, `permission_scope_hash` (SHA-256 prefix, no raw principals), and per-item optional `generation_id`, `exact_digest`, `page_start`/`page_end` (preserving `page_number: int | None`, `block_id: str | None`, `location: dict | None`).

### SC-04 — `shared.assessment_envelope.v1` (D → E)
Adopt D's `component-d.assessment.v1` (`AssessmentEnvelope`) + `DecisionProjection`, paired with an agreed versioned `EvidenceMap` payload (per-requirement status, citations with `representation_id`/`binding`, `required_terms`, `authoritative`, `complete`) so E's `MappedAssessor` can bind decisions deterministically without inferring spans.

### SC-05 — `shared.citation_ref.v1` (Unified Citation)
Fields: `chunk_id`, `document_id`, `document_version`, `generation_id: str | None`, `representation_id: str | None`, `page_number: int | None` (nullable for non-PDF), `page_start: int | None`, `page_end: int | None`, `location: dict | None`, `section_path: list[str]`, `source_block_ids: list[str]`, `exact_digest: str | None`, `char_start: int | None`, `char_end: int | None`, `cell: str | None`, `authority_level: str | None`.

### SC-06 — `shared.identity_context.v1` (Platform → All)
`user_id: str`, `tenant_id: str` (canonical format per OD-02), `principals: frozenset[str]` (canonical prefixed form `^(group|user|role):\S(.*\S)?$` per B's `PRINCIPAL_PATTERN`, approved under OD-01).

### SC-07 — `shared.refinement_request.v1` (E → C)
Initial call: `refinement=None` (`attempt=0` in snapshots). Subsequent refinements: `attempt: 1, 2` with `missing_information`, `seen_chunk_ids`, and remaining `deadline_ms`.

---

## 6. Open Architectural Decisions (HUMAN APPROVAL REQUIRED)
- **OD-01 (Canonical Principal Format):** Adopt B's `group:*` / `user:*` / `role:*` canonical principal pattern across Platform, A, C, D, E?
- **OD-02 (Tenant ID Casing):** Canonical format (`"TENANT_ACME"` vs `"acme"`).
- **OD-03 (Component B Merge Target):** Merge `origin/b/integration-fixes` (`abe24f4`) rather than `origin/component-B` (`8027e0f`), and remove its outdated `component_a/` v1.0 copy in favor of `origin/Component-A` v1.1 (`ccba63f`).
- **OD-04 (Python Version Standard):** Standardize on Python **3.11.x** (A's pin `<3.12`) or relax A to support **3.12.x** (current `.venv`).
- **OD-05 (Component C Git History & Layout):** Re-parent `origin/component_C` (`5c4755a`) onto `origin/main` (`8e9ffe4`) and decide whether to keep root `c_retrieval/` or move to `component_c/`.
- **OD-06 (D `EvidenceMap` & Registry):** Confirm whether D emits `EvidenceMap` directly in SC-04 or as a sidecar, and who supplies `SourceRecord` registry metadata.
- **OD-07 (E Conditional Sufficiency Policy):** Confirm whether `conditionally_sufficient` maps to `Outcome.PARTIAL` or stays `Outcome.ABSTAINED` in production.

---

## 7. Final Integration Sequence
1. Approve **OD-01 through OD-07**.
2. Merge `origin/Component-A` v1.1 (`ccba63f`) to `main` first (authoritative `component_a/`).
3. Update `origin/b/integration-fixes` (`abe24f4`) to drop its stale `component_a/` v1.0 copy and consume A v1.1 `Delivery` (`SC-01`), then merge B.
4. Re-parent `origin/component_C` (`5c4755a`) onto `main`, adapt `b_adapter.py` to B's real facade (`SC-02`), add `trace_id`/`permission_scope_hash`/`generation_id`/`exact_digest` (`SC-03`), then merge C.
5. Update `Component-D` (`8529dbd`) `CResultItem` (`P1-01`), `RetrievalSnapshot.attempt` (`P1-02`), `CitationRef` (`SC-05`), and `EvidenceMap` (`SC-04`), then merge D.
6. Update `origin/Component-E` (`a2425d6`) principal formatting (`SC-06`), B `lookup_by_revision` citation wiring (`SC-05`), and conditional sufficiency policy (`OD-07`), then merge E.
7. Run end-to-end A → B → C → D → E integration tests.
