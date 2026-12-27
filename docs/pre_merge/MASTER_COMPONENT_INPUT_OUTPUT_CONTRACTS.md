# Master Component Input/Output Contracts

> **Project:** `grounded-rag-harness`  
> **Document status:** Authoritative pre-merge reference (proposed contracts pending owner/coordinator approval — **none** are silently treated as approved).  
> **Latest refs verified:** `origin/main` (`1fcf4b5`), `origin/Component-A` (`ccba63f`), `origin/b/integration-fixes` (`66ab8af`), `origin/component_C` (`5c4755a`), `Component-D` (`8529dbd`), `origin/Component-E` (`a2425d6`).  
> **Companion document:** [MASTER_INTEGRATION_AND_PRE_MERGE_ACTION_PLAN.md](MASTER_INTEGRATION_AND_PRE_MERGE_ACTION_PLAN.md)

Status labels used throughout this document:
- **CURRENT IMPLEMENTATION** — verified directly in the component's source code.
- **PROPOSED CONTRACT** — recommended shared schema pending joint approval.
- **APPROVED CONTRACT** — explicitly confirmed by the project coordinator *(none yet in this snapshot)*.
- **UNIMPLEMENTED CHANGE** — required alignment work not yet completed.

---

## 1. Project Overview

`grounded-rag-harness` is a five-component, permission-aware, evidence-first Retrieval-Augmented Generation (RAG) system. Each component is developed independently so owners can build, test, and iterate without blocking each other. Shared contracts ensure that when the five components are connected, every ID, permission, digest, citation, and error crosses boundaries intact.

| Component | Branch (Verified) | Package Path | Primary Responsibility |
| :--- | :--- | :--- | :--- |
| **A** — Ingestion & Protection | `origin/Component-A` (`ccba63f`) | `component_a/` | File intake, malware/YARA-X scan, 5 format parsers + OCR, PII/secret redaction, versioning, v1.1 handoff (`Delivery` / `Representation`) |
| **B** — Indexing, Lifecycle & Search | `origin/b/integration-fixes` (`66ab8af`, extends `origin/component-B` `8027e0f`) | `component_b/` | Structure-aware chunking, `ChunkOrigin` spans/digests, embedding + rollover, Postgres/pgvector storage, permission-aware search/lookup facade |
| **C** — Permission-Aware Retrieval | `origin/component_C` (`5c4755a`) | `c_retrieval/` *(repo root)* | Query validation, deterministic classification, planning, permission filter construction, concurrent hybrid search, RRF fusion, stateless bounded refinement |
| **D** — Evidence Assessment | `Component-D` (`8529dbd`) | `component_d/` | 8-stage validation, reranking, selection, authority/provenance, conflict detection, query coverage, context packing, sufficiency packaging |
| **E** — Orchestration, Verification & Publication | `origin/Component-E` (`a2425d6`) | `component_e/` | Request admission, SQLite state machine, budgets/deadlines/cancellation, refinement loop, grounding/verification, gateway, HTTP/service publication |

---

## 2. Complete Dependency Graph (Data Flow vs. Control Flow)

### 2.1 Main Data Flow

```mermaid
flowchart LR
    DOC["Document Upload + Signed Context"] --> A["Component A (Ingestion)"]
    A -->|"SC-01: Delivery (Representation + NormalizedDocument)"| B["Component B (Index & Search Facade)"]
    B -->|"SC-02: SearchResponse / ChunkRecord / ChunkOrigin"| C["Component C (Retrieval)"]
    C -->|"SC-03: RetrievalResult"| D["Component D (Evidence Assessment)"]
    D -->|"SC-04: AssessmentEnvelope + EvidenceMap"| E["Component E (Orchestrator)"]
    E --> FINAL["Verified Response / Partial / Abstention / Error"]
```

### 2.2 Control Flow vs. Data Flow (Resolving C → D vs. E → D)

**Why there was ambiguity:** In the data diagram, C produces chunks that D assesses. At runtime, however, **Component E is the controller**—it owns the SQLite state machine, deadlines, budgets, cancellation, and retry loop. **Component C is stateless** and **Component D never calls C**.

```mermaid
sequenceDiagram
    participant E as Component E (Controller)
    participant C as Component C (Stateless Retrieval)
    participant B as Component B (Index & Facade)
    participant D as Component D (Evidence Assessment)

    E->>C: RetrievalRequest (attempt=0 / refinement=None)
    C->>B: SC-02 SearchRequest (SearchContext + canonical principals)
    B-->>C: SearchResponse (ChunkRecord[])
    C-->>E: SC-03 RetrievalResult (full payload)
    E->>D: SC-03 RetrievalResult + SC-06 IdentityContext
    D-->>E: SC-04 AssessmentEnvelope + EvidenceMap
    opt evidence_status == insufficient AND budget/attempts remain
        E->>C: SC-07 RefinementRequest (attempt=1..2, missing_info, seen_ids)
        C->>B: Widened / reformulated SearchRequest
        B-->>C: New SearchResponse
        C-->>E: Updated SC-03 RetrievalResult
        E->>D: Accumulated SC-03 candidates + SC-06
        D-->>E: Reassessed SC-04 AssessmentEnvelope + EvidenceMap
    end
    E->>B: Optional SC-05 lookup_by_revision / get_origins revalidation
    E-->>E: Verify claims, output rails, commit receipt
```

- **Direct dependencies:** A → B (offline ingestion), B → C (search), C ↔ E (retrieval/refinement), D ↔ E (assessment), B → E (source revalidation).
- **Indirect / logical data flow:** A → B → C → D → E (provenance, versions, digests, citations must survive every hop).
- **Optional dependencies:** C FastAPI/OTel wrappers (`fastapi`, `uvicorn`, `opentelemetry-api`); D local ML providers (`sentence-transformers`, `torch`); E hosted inference (`component_e/gemini.py`).
- **Runtime vs. Build-time:** A requires Python `>=3.11,<3.12` + Tesseract + spaCy/Presidio/YARA-X; B uses Postgres/pgvector + `uv`; C & E are pure Python stdlib at runtime (C: `3.10+`, E: `3.11+` + SQLite); D uses `pydantic>=2` at core.

---

## 3. Component-by-Component Input/Output Reference

### Component A — Ingestion and Protection (`origin/Component-A`, `ccba63f`)
- **3.1 Purpose:** Validate, scan, parse (incl. OCR), redact PII/secrets, version, and package documents for B.
- **3.2 Current input** (`component_a/app/schemas/input.py` — `IngestionRequest`, `extra="forbid"`):
  - `filename: str` (required, min_length=1, hint only), `source_id: str` (req), `source_ref: str` (req).
  - `tenant_id: str | None` (default `None`, checked in Stage 01), `access_context: dict | None` (default `None`), `context_signature: str | None` (HMAC-SHA256).
  - `declared_mime_type: str | None`, `title: str | None`, `language: str | None`.
- **3.3 Current output** (`component_a/app/schemas/output.py` + `app/schemas/companion.py`):
  - `NormalizedDocument` (`schema_version="1.0"`): `ingestion_id`, `trace_id`, `document_id`, `document_version` (`^v[1-9][0-9]*$`), `version_action` (`"new"|"revision"`), `previous_version`, `content_hash` (`sha256:...` of original bytes), `tenant_id`, `source_type` (`pdf|docx|txt|csv|html`), `mime_type`, `title`, `language`, `page_count`, `provenance` (`Provenance` w/ UTC `ingested_at`), `access_context: dict`, `pages: list[Page]` (`page_number: int | None` — `null` for non-PDF!), `tables: list[Table]`, `processing_status` (`completed|partial`), `security_status`, `redaction_status`, `redaction_summary`, `failed_pages`, `warnings`, `errors`.
  - Companion v1.1 (`companion.py`):
    - `Representation` (`component-a.representation/1`): `representation_id` (`^rep-[0-9a-f]{32}$`), `generation`, `representation_action` (`new|revision|reprocess`), `supersedes`, `content_hash`, `protected_digest` (SHA-256 of canonical JSON of released `NormalizedDocument`), `access_digest`, `policy_version`, `extractor_version`, `lineage_ref`, `warning_codes`, `merged_cell_tables`, `released_at`.
    - `Delivery` (`component-a.delivery/1`): `representation: Representation`, `document: NormalizedDocument` (validated via `binding_problems()`).
    - `IntakeNotice` (`component-a.notice/1`): non-indexable jobs (`held|duplicate|rejected|quarantined|failed`).
    - `Receipt` (`component-a.receipt/1`): B's acknowledgement (`activated|duplicate|rejected|failed`).
- **3.4 Expected input:** `IngestionRequest` with canonical `tenant_id` (OD-02) and typed `access_context` (OD-01).
- **3.5 Expected output:** **SC-01 (`component-a.delivery/1`)** to B; `IntakeNotice` never indexed.
- **3.6 Changes required:** Type `access_context` once OD-01 approved; align `tenant_id` (OD-02); review Python `<3.12` pin (OD-04); merge to `main` before B.
- **3.7 Validation rules:** HMAC signature check before reading bytes; size-limited read; magic-byte format detection; YARA-X + PDF/DOCX risk scan; post-redaction re-scan; Pydantic `extra="forbid"`; `Delivery` checks `binding_problems()`.
- **3.8 Error handling:** 16 error codes mapped to `OUTCOME_RULES` (`rejected|failed|quarantined|duplicate`), `SAFE_MESSAGES` (never document content), `Retry.NO | AFTER_FIX | LIMITED`. Partial records held unless `allow_partial_delivery=True`.
- **3.9 Dependencies:** `pydantic==2.14.4`, `pydantic-settings`, `beautifulsoup4`, `pdfplumber`, `pdfminer.six`, `pypdf`, `pypdfium2`, `pytesseract`, `python-docx`, `pillow`, `presidio_*`, `spacy` + `en_core_web_lg`, `yara-x`, Tesseract OS binary.
- **3.10 Tests:** `component_a/tests/{contract,unit,integration}/` + scenario runner *(not executed in this audit — requires Python 3.11 + OCR/NLP env)*.

### Component B — Indexing, Lifecycle and Search (`origin/b/integration-fixes`, `66ab8af`)
- **3.1 Purpose:** Convert A's released records into versioned, permission-filtered hybrid search indexes (Postgres + pgvector) with exact `ChunkOrigin` traceability.
- **3.2 Current input** (`component_b/adapters/component_a.py`, `component_b/contracts/document.py`):
  - `load_component_a(payload)` expects `NormalizedDocument` (v1.0) + `IngestionManifest` (`document_id`, `tenant_id`, `source_path`, `filename`, `doc_type`, `owner_department`, `access_control: list[str] | None`, `trust_level`, `effective_date`, `supersedes`).
  - Note: `resolve_access_control()` **prefixes `allowed_groups` with `group:`** and intersects with `manifest.access_control` (fail-closed `B_ACL_MISSING` if empty).
  - Read side (`component_b/contracts/search.py`): `SearchRequest(context: SearchContext, query_text, query_vector, embedding_version, k=30 [1..200], filters: SearchFilters)`, `ChunkIdsRequest`, `ChunkRequest`, `LookupRequest(items: list[RevisionRef])`.
- **3.3 Current output:**
  - `SearchResponse` (`component-b.search.v1`): `request_id`, `search_type`, `index_version`, `results: list[SearchResult(rank, score, chunk: ChunkRecord)]`, `returned`, `filtered_out_by_acl: None`, `took_ms`, `status`, `error: BError | None`.
  - `ChunkRecord`: `chunk_id`, `parent_id`, `document_id`, `document_version`, `tenant_id`, `text`, `context_header`, `chunk_type`, `section_path`, `page_start`, `page_end`, `locator`, `char_start`, `char_end`, `ordinal`, `token_count`, `text_hash`, `metadata` (`ChunkMetadata` incl. `access_control`, `acl_version`, `trace_id`, `source_block_ids`), `chunker_version`, `generation_id`, `status`, `is_latest`, `embedding_version`.
  - `ChunkOrigin` (`component_b/contracts/origin.py`): `exact_digest` (SHA-256 of stored UTF-8 text), `text_hash`, `source_block_ids`, contiguous `segments`, `page_start`, `page_end`, `heading_path`.
  - `RevisionLookupResponse` (`component-b.lookup.v1`): `items: list[LookupItem(document_id, document_version, generation_id, chunks=[LookupChunk(chunk, origin)])]`.
- **3.4 Expected input:** **SC-01 (`component-a.delivery/1`)** + `IngestionManifest` (if business labels needed); **SC-06** canonical principals in `SearchContext`.
- **3.5 Expected output:** **SC-02 (`component-b.search.v1` / `component-b.lookup.v1`)** + `Receipt` (`component-a.receipt/1`).
- **3.6 Changes required:** Remove stale `component_a/` v1.0 copy on B branch; accept A v1.1 `Delivery` and store `representation_id`; emit `Receipt`; align `tenant_id` (OD-02).
- **3.7 Validation rules:** `extra="forbid"` on all facade models; `PRINCIPAL_PATTERN = r"^(group|user|role):\S(.*\S)?$"` on `SearchContext.principals`; strict `deadline_ms > 0`; `filtered_out_by_acl` always `null`.
- **3.8 Error handling:** `BError` (`error_code`, `message` with no document text, `retryable`, `stage`, `document_id`, `document_version`, `request_id`, `index_version`, `took_ms`, `resulting_state`). Failed docs quarantined/never searchable.
- **3.9 Dependencies:** Postgres + pgvector, `psycopg`, `pgvector`, `pydantic`, OpenTelemetry (optional), `uv.lock`.
- **3.10 Tests:** `tests/test_{chunker,contracts,facade,failures_and_versions,generations,origins,public_contract,store}.py` *(not executed here — requires Postgres/pgvector)*.

### Component C — Permission-Aware Retrieval (`origin/component_C`, `5c4755a`)
- **3.1 Purpose:** Validate query/identity, classify deterministically, plan keyword/hybrid retrieval, build permission filter, run concurrent BM25 + vector search, fuse with RRF, mask restricted parents, handle stateless bounded refinement, emit zero-text traces.
- **3.2 Current input** (`c_retrieval/models.py`): `RetrievalRequest(request_id, trace_id, query, identity: Identity | None, budget: Budget | None, refinement: Refinement | None)`. Backend: `SearchableKB` (`keyword_search`, `vector_search`, `get_chunks`) wrapped by `ComponentBAdapter`.
- **3.3 Current output** (`c_retrieval/models.py`, `c_retrieval/contract.py`): `RetrievalResultSet` — `query_id`, `original_query`, `retrieval_strategy` (`"hybrid"|"keyword"`), `status` (`completed|empty|exhausted|error`), `status_reason`, `warnings`, `results[]` (`chunk_id`, `document_id`, `document_version`, `text`, `page_number: int | None`, `parent_id`, `section_path`, `sub_query_ids`, `vector_score`, `keyword_score`, `fused_rank`, `provenance`, `metadata`, `block_id: str | None`, `location: dict | None`), `error`.
- **3.4 Expected input:** `RetrievalRequest` with **SC-06** canonical principals and **SC-07** refinement.
- **3.5 Expected output:** **SC-03 (`shared.retrieval_result.v1`)** adding `schema_version`, `trace_id`, `permission_scope_hash`, `generation_id`, `exact_digest`, `page_start`/`page_end`.
- **3.6 Changes required:** Re-parent unrelated Git history onto `origin/main` (OD-05); adapt `c_retrieval/adapters/b_adapter.py` to B's actual `facade/search.py` (SC-02); add `trace_id`, `permission_scope_hash`, `generation_id`, `exact_digest`.
- **3.7 Validation rules:** Non-empty `Identity`, query length `<= query_max_chars`, `deadline_ms > 0`; finite non-bool scores; `fused_rank >= 1`; `page_number >= 1 or None`; valid `location.kind`.
- **3.8 Error handling:** Never raises; returns `status="error"` with `ErrorInfo(code, message, retryable)`. Non-retryable: `missing_identity`, `invalid_query`, `invalid_budget`. Retryable: `backend_timeout`, `backend_failure`. Degraded warnings for single-kind failure.
- **3.9 Dependencies:** Pure Python 3.10+ stdlib at runtime. Dev: `pytest>=8`, `hypothesis>=6.100`, `httpx>=0.27`, `opentelemetry-sdk>=1.24`. Optional: `fastapi`, `uvicorn`, `opentelemetry-api`.
- **3.10 Tests:** `tests/test_*.py` incl. `test_component_a_alignment.py` & `test_cross_component_contracts.py` *(not executed from remote ref)*.

### Component D — Evidence Assessment (`Component-D`, `8529dbd`)
- **3.1 Purpose:** Run 8-stage validation, reranking, evidence selection, authority/provenance, conflict detection, query coverage, context packing, and deterministic sufficiency packaging with optimization runtime & observability.
- **3.2 Current input:** `EvidenceInput` (`component_d/contracts.py`); `RetrievalSnapshot` (`component-d.c-snapshot.v1`, `attempt >= 1`, wrapping `CRetrievalResult` in `component_d/integration_contract.py`); `extract_component_c_envelope()` / `from_component_c_dict()`.
- **3.3 Current output:** `EvidencePackage` (`processing_status: ok|error`, `evidence_status: sufficient|conditionally_sufficient|insufficient|None`, `error`, `packed_context`, `citations: tuple[CitationRef, ...]`, `missing_information`, `conflicts`, `coverage_summary`, `provenance_summary`, `token_usage`, `warnings`, `overall_score`, `assessment_reason`, `decision_details`). Wire: `AssessmentEnvelope` (`component-d.assessment.v1`), `DecisionProjection` (`component-d.decision.v1`).
- **3.4 Expected input:** **SC-03** (`page_number: int | None`, `block_id`, `location`, `generation_id`, `exact_digest`) with `attempt >= 0` (**SC-07**).
- **3.5 Expected output:** **SC-04 (`shared.assessment_envelope.v1`)** including agreed `EvidenceMap` sidecar + **SC-05** `CitationRef`.
- **3.6 Changes required:** Update `CResultItem` (`page_number: int | None`, `block_id`, `location`, `generation_id`, `exact_digest`, `page_start`/`page_end`); change `RetrievalSnapshot.attempt` to `ge=0`; extend `CitationRef` to SC-05; emit `EvidenceMap` (OD-06); align `from_component_c_dict` `document_version` check with Stage 1; re-export JSON Schemas.
- **3.7 Validation rules:** Pydantic `extra="forbid"`, `allow_inf_nan=False`, strict separation between `processing_status="error"` and `evidence_status`; non-negative `token_usage`.
- **3.8 Error handling:** Returns `EvidencePackage(processing_status="error", error=ProcessingError(...))` — never collapses errors into `insufficient`.
- **3.9 Dependencies:** `pydantic>=2` at core; optional `sentence-transformers`/`torch` for local cross-encoder/NLI. Dev: `pytest`.
- **3.10 Tests:** `component_d/tests/` — **357 passed, 6 warnings in 4.88s (verified live)**.

### Component E — Orchestration, Verification and Publication (`origin/Component-E`, `a2425d6`)
- **3.1 Purpose:** Admit requests idempotently into SQLite, enforce deadlines/cancellation/budgets, orchestrate C→D refinement loops, verify claims/citations/access leases, route inference, apply output rails, and commit receipts.
- **3.2 Current input:** `Identity(user_id, tenant_id, subjects)`, `Request(key, query, expires_ms)`. Adapters: `ComponentC` (`component_e/retrieval.py`), `MappedAssessor` (`component_e/assessment.py`), `sources.resolve()` (`component_e/sources.py`).
- **3.3 Current output:** `Run(run_id, trace_id, deadline_ms, stage, version, outcome: partial|verified|abstained|failed|cancelled|clarification_required)` + committed `PublishableResponse` (`Envelope`).
- **3.4 Expected input:** **SC-06** canonical principals; **SC-03** full retrieval results; **SC-04** `AssessmentEnvelope` + `EvidenceMap`.
- **3.5 Expected output:** **SC-07** `RefinementRequest` to C; verified response/abstention with **SC-05** citations.
- **3.6 Changes required:** Canonical principals (OD-01); finalize `EvidenceMap` with D (OD-06); key duplicate check in `retrieval.py` on `(document_id, document_version, chunk_id)`; wire `sources.resolve()` to B's `lookup_by_revision` + `ChunkOrigin.exact_digest`; confirm `conditionally_sufficient` policy (OD-07).
- **3.7 Validation rules:** Strict `EvidenceMap` binding (`request_id`, `attempt`, `question`, `authoritative`, `complete`, `representation_id`, `binding`, `required_terms`); citation digest & span check before publication; rails screening on untrusted text.
- **3.8 Error handling:** `HarnessError` codes; `processing_status="error"` → `Outcome.FAILED`; insufficient/exhausted → `Outcome.ABSTAINED`; cancellation → `Outcome.CANCELLED`.
- **3.9 Dependencies:** Python 3.11+ stdlib + SQLite only at runtime; optional lockfile `component_e/optional.lock`.
- **3.10 Tests:** `component_e/tests/*` *(not executed from remote ref)*.

---

## 4. Shared Integration Contracts (SC-01 through SC-07)

### SC-01: A → B — `shared.delivery.v1` *(PROPOSED — based on A v1.1 `component-a.delivery/1`)*
- Wraps `Representation` + `NormalizedDocument` (v1.0). B populates `Generation.representation_id`, verifies `protected_digest` (SHA-256 of canonical JSON of the released `NormalizedDocument`), and returns `Receipt` (`component-a.receipt/1`).
- **Idempotency:** same `representation_id` → `Receipt(status="duplicate")`. Changed policy/ACL/bytes → new `representation_id`.

### SC-02: B → C / E — `component-b.search.v1` & `component-b.lookup.v1` *(CURRENT in B; PROPOSED as authoritative)*
- C adapts solely in `c_retrieval/adapters/b_adapter.py` to call `SearchRequest(context=SearchContext(...), ...)` and parse `SearchResponse(results=[SearchResult(rank, score, chunk: ChunkRecord)])`.
- E calls `lookup_by_revision(LookupRequest)` for post-generation source/digest revalidation.

### SC-03: C → D / E — `shared.retrieval_result.v1` *(PROPOSED)*
- Adds `schema_version`, `trace_id`, `permission_scope_hash` (SHA-256 hash prefix — **no raw principals**), and per-item optional `generation_id`, `exact_digest`, `page_start`, `page_end` alongside C's existing `page_number: int | None`, `block_id: str | None`, `location: dict | None`.

### SC-04: D → E — `shared.assessment_envelope.v1` *(PROPOSED — requires D/E sign-off under OD-06)*
- Pairs `AssessmentEnvelope` (`component-d.assessment.v1`) with an explicit `EvidenceMap` containing `request_id`, `attempt`, `question`, `revision` (`assessment_id`), `authoritative: frozenset[str]`, `complete: frozenset[str]`, and per-requirement `Requirement(key, status, citations, required_terms, ...)`.

### SC-05: `shared.citation_ref.v1` *(PROPOSED)*
- Unified fields: `chunk_id`, `document_id`, `document_version`, `generation_id: str | None`, `representation_id: str | None`, `page_number: int | None`, `page_start: int | None`, `page_end: int | None`, `location: dict | None`, `section_path: list[str]`, `source_block_ids: list[str]`, `exact_digest: str | None`, `char_start: int | None`, `char_end: int | None`, `cell: str | None`, `authority_level: str | None`.
- **CRITICAL DIGEST DISTINCTION:**
  - **A's `protected_digest`** = SHA-256 of the canonical JSON of the *entire released `NormalizedDocument`* (binds pages, tables, locations, and access context).
  - **B's `exact_digest`** = SHA-256 of the UTF-8 *stored chunk text* (used for chunk citation integrity in E).
  - **They are NOT interchangeable.**

### SC-06: `shared.identity_context.v1` *(PROPOSED — OD-01 & OD-02)*
- `user_id: str`, `tenant_id: str` (canonical casing per OD-02), `principals: frozenset[str]` mapped semantically to `group:<name>`, `user:<id>`, or `role:<name>` (never blindly prefixing unknown strings; fail closed on ambiguous/empty principals; never log raw principals or place them in `permission_scope_hash`).

### SC-07: E → C — `shared.refinement_request.v1` *(PROPOSED — matches E's `retrieval.py` & C's `refinement.py`)*
- Initial call: `refinement = None` (`attempt = 0` in `RetrievalSnapshot`).
- Retries: `attempt = 1` (widen), `attempt = 2` (reformulate missing info), with `missing_information`, `seen_chunk_ids`, and remaining `deadline_ms`.

---

## 5. Field-Mapping Tables

### A → B (SC-01)
| Producer field (A) | Consumer field (B) | Producer type | Consumer type | Required? | Transformation | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `representation.representation_id` | `generation.representation_id` | `str` | `str \| None` | Yes | Direct copy | **UNIMPLEMENTED in B** |
| `document.content_hash` | `generation.original_content_hash` | `str (sha256:...)` | `str` | Yes | Direct copy | Match |
| `document.access_context.allowed_groups` | `access_control` | `list[str]` | `list[str]` | Yes | Prefix `group:` + intersect manifest (fail-closed) | Match (align OD-01) |
| `document.pages[].page_number` | `InputPage.page_number` | `int \| None` | `int \| None` | Yes | Direct copy (`None` for non-PDF) | Match |
| `document.pages[].location` | `InputPage.locator` | `Location` | `Locator` | Yes | Copy fields + `page_label` | Match |

### B → C (SC-02)
| Producer field (B) | Consumer field (C `b_adapter.py`) | Producer type | Consumer type | Required? | Transformation | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `SearchContext.principals` | `AccessFilter.subjects` | `list[str]` (`group:\|user:\|role:*`) | `frozenset[str]` | Yes | Semantic prefixing (OD-01) | **MISMATCH (P0-01)** |
| `SearchResponse.results[].chunk` | `Chunk` | `ChunkRecord` | `Chunk` | Yes | Unwrap `SearchResult` | **MISMATCH (P0-05)** |
| `chunk.page_start` | `chunk.page_number` | `int \| None` | `int \| None` | Yes | Map `page_start` (keep `page_start`/`page_end`) | **MISMATCH (P0-05)** |
| `chunk.locator` | `chunk.location` | `Locator \| None` | `dict \| None` | No | `model_dump()` | **MISMATCH (P0-05)** |
| `chunk.metadata.source_block_ids` | `chunk.block_id` | `list[str]` | `str \| None` | No | First ID + preserve full list | **MISMATCH (P0-05)** |
| `chunk.generation_id` | _(absent)_ | `str` | `str \| None` | Proposed | Pass through | **UNIMPLEMENTED in C** |

### C → D (SC-03)
| Producer field (C) | Consumer field (D `CResultItem`) | Producer type | Consumer type | Required? | Transformation | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `results[].page_number` | `CResultItem.page_number` | `int \| None` | `int` | Yes | Change D to `int \| None` | **MISMATCH (P1-01)** |
| `results[].block_id` | _(forbidden by `extra="forbid"`)_ | `str \| None` | `str \| None` | No | Add to D `CResultItem` | **MISMATCH (P1-01)** |
| `results[].location` | _(forbidden by `extra="forbid"`)_ | `dict \| None` | `dict \| None` | No | Add to D `CResultItem` | **MISMATCH (P1-01)** |
| `RetrievalSnapshot.attempt` | `attempt` | `0` initial, `1..2` retry | `int (ge=1)` | Yes | Change D to `ge=0` | **MISMATCH (P1-02)** |

### D → E (SC-04) & E → C (SC-07)
| Producer field | Consumer field | Producer type | Consumer type | Required? | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| D `AssessmentEnvelope` | E `adapt_assessment` | `component-d.assessment.v1` | `dict` | Yes | Match (schema version) |
| D _(missing)_ | E `EvidenceMap` sidecar | — | `EvidenceMap` | Yes if `sufficient` | **MISMATCH (P0-06)** |
| D `CitationRef` | E `sources.Citation` | Partial (no `digest`/`start`/`end`/`representation_id`) | Full span + digest | Yes | **MISMATCH (P0-06 / SC-05)** |
| E `Refinement(attempt=context.attempt - 1)` | C `Refinement.attempt` | `1 \| 2` (`None` initial) | `1 \| 2` (`None` initial) | Yes | **Match** |

---

## 6. Global Validation & Security Rules
- Explicit `schema_version` on every wire envelope; reject unknown versions.
- Fail closed on missing/empty/ambiguous `tenant_id`, `principals`, or `access_control`.
- Never put raw query text, chunk text, or raw principals into logs, error messages, or `permission_scope_hash`.
- Never collapse `processing_status="error"` into `evidence_status="insufficient"`.
- Keep `document_version` separate everywhere (never merge `v1` and `v2`).
- Keep A's `protected_digest` and B's `exact_digest` strictly distinct.

---

## 7. End-to-End Example (Illustrative Values)
1. **A** ingests `leave_policy.pdf` (page 5, `"Sick leave: 10 days"`, `tenant_id="acme"`, `allowed_groups=["all-employees"]`), redacts PII, creates `Representation(representation_id="rep-abc...", protected_digest="sha256:aaa...")`, wraps `Delivery`.
2. **B** indexes chunks, sets `access_control=["group:all-employees"]`, computes `ChunkOrigin.exact_digest="sha256:bbb..."`, returns `Receipt(status="activated")`.
3. **E** receives query `"How many sick days do I get?"` with `Identity(user_id="alice", tenant_id="acme", principals={"group:all-employees"})` and calls **C** (`refinement=None`).
4. **C** calls **B** `SearchRequest`, runs RRF fusion, returns `RetrievalResult(status="completed", results=[...])`.
5. **E** forwards full `RetrievalResult` to **D**. **D** runs Stages 1–8 and returns `AssessmentEnvelope(evidence_status="sufficient")` + `EvidenceMap`.
6. **E** optionally revalidates citations via **B** `lookup_by_revision`, checks output rails, and commits the verified response with receipt.

---

## 8. Contract Approval Status
| Contract ID | Version | Producer | Consumer | Current Status | Final Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **SC-01** | `shared.delivery.v1` | A | B | A emits v1.1 `Delivery`; B reads v1.0 | **PROPOSED — Pending A/B approval** |
| **SC-02** | `component-b.search.v1` | B | C, E | B implemented; C adapter pending | **PROPOSED — Pending B/C approval** |
| **SC-03** | `shared.retrieval_result.v1` | C | D, E | C updated; D `CResultItem` pending | **PROPOSED — Pending C/D/E approval** |
| **SC-04** | `shared.assessment_envelope.v1` | D | E | D emits envelope; `EvidenceMap` pending | **PROPOSED — Pending D/E approval** |
| **SC-05** | `shared.citation_ref.v1` | All | All | Fragmented | **PROPOSED — Pending team approval** |
| **SC-06** | `shared.identity_context.v1` | Platform | All | Principal/tenant mismatch | **PROPOSED — Pending OD-01 & OD-02** |
| **SC-07** | `shared.refinement_request.v1` | E | C | E↔C aligned; D `attempt>=0` pending | **PROPOSED — Pending C/D/E approval** |

---

## 9. Glossary
- **Branch:** A separate line of development in Git (e.g., `Component-D`).
- **Commit:** A saved snapshot of changes in Git history.
- **Merge:** Combining changes from one Git branch into another.
- **Contract:** The agreed rules for how two components talk (field names, types, errors).
- **Schema:** A machine-checked definition of a data structure (e.g., Pydantic model or JSON Schema).
- **Adapter:** A small translation layer converting one component's format into another's.
- **Producer:** The component that sends data.
- **Consumer:** The component that receives data.
- **Provenance:** Metadata proving where data came from (source ID, version, timestamp, extractor).
- **Idempotency:** Running the same operation twice produces the same result without duplicate side effects.
- **Refinement:** A bounded follow-up retrieval attempt triggered by E when D reports missing evidence.
- **EvidenceMap:** The per-requirement sidecar binding D's decision to exact citations and authority/completeness attestations expected by E.
