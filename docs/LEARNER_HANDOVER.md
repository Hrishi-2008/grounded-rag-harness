# Grounded RAG Harness — Learner Handover Guide

Welcome! This guide explains how the **Grounded RAG Harness** is organized, how to run it locally, and how a team of four learners can safely extend it without breaking shared contracts.

---

## 1. What This Project Does

The Grounded RAG Harness answers user questions **only from authorized, verifiable document passages**. Instead of blindly trusting an LLM, it separates:
- **Getting clean, protected documents in** (Component A)
- **Indexing, versioning, and locking them down by permission** (Component B)
- **Finding the best allowed passages for a question** (Component C)
- **Checking whether those passages actually support an answer without contradictions or gaps** (Component D)
- **Running the workflow, enforcing budgets/deadlines, verifying every citation, and deciding whether to publish or abstain** (Component E)

---

## 2. Why Five Components?

Splitting the system into five independent components keeps each piece:
- **Small enough to learn and test in isolation**
- **Safe by design** (permission checks and verification gates cannot be skipped by accident)
- **Replaceable** (e.g., you can swap an offline fixture for PostgreSQL or a deterministic verifier for an LLM verifier without rewriting the whole app)

---

## 3. Component Ownership

| Component | Directory | What It Owns | What It Must NOT Own |
|---|---|---|---|
| **A** — Ingestion & Protection | `component_a/` | Document intake, parsing (PDF/DOCX/TXT/CSV/HTML), redaction, `NormalizedDocument`, `Representation`, `Delivery`, `IntakeNotice`, `protected_digest`. | Storage, chunking, search, retrieval fusion, or orchestration. |
| **B** — Indexing, Lifecycle & Search | `component_b/` | Delivery validation (`load_delivery`, `ingest_delivery`), metadata enrichment, chunking, embeddings, PostgreSQL/pgvector/BM25 storage, document lifecycle, ACL enforcement, `exact_digest`, M6 read facade. | Query planning, RRF fusion, evidence sufficiency, or final answer publication. |
| **C** — Permission-aware Retrieval | `c_retrieval/` | Query normalization/classification, search planning, parallel keyword+vector calls, Reciprocal Rank Fusion (RRF), sub-query merging, bounded refinement (rungs 1–2), `permission_scope_hash`. | Storing chunks, computing embeddings, judging sufficiency, or managing E's global retry loop. |
| **D** — Evidence Assessment | `component_d/` | 8-stage assessment pipeline (validation, reranking, selection, authority, conflicts, coverage, context packing, packaging), `AssessmentEnvelope`, `component-d.support-map.v1` sidecar with **chunk-relative** citation offsets. | Database storage, search execution, or pipeline orchestration/publication. |
| **E** — Orchestration & Verification | `component_e/` | Controller state machine, budgets, deadlines, cancellation, provider gateway/fallback, refinement loop control, citation/binding verification, fail-closed publication & persistence. | Direct DB queries into B's tables, retrieval fusion, or evidence ranking. |
| **Base App** | `rag_base/` | Thin composition layer (`BaseHarness`, `ComponentDAssessor`) and offline synthetic demo (`rag_base.demo`). | Provider implementations or new business logic. |

---

## 4. Data Flow vs. Runtime Control Flow

**Document pipeline (offline):**
```text
Raw Doc -> Component A --(component-a.delivery/1)--> Component B (ingest_delivery -> Postgres)
                                                          ^-- (component-a.receipt/1)
```

**Query pipeline (online runtime):**
```text
User Query + Verified Identity
      |
      v
  Component E (Orchestrator, deadlines, budgets, cancellation)
      |
      +--> Component C (Plan, parallel search, RRF, merge)
      |         |
      |         +--> Component B facade (ACL + tenant SQL filter before top_k)
      |         <--  SearchResponse / ChunkRecord / ChunkOrigin / ParentChunk
      |<-- RetrievalResultSet (with SC-03/SC-05 provenance)
      |
      +--> Component D (8-stage assessment + chunk-relative SupportMap)
      |<-- AssessmentEnvelope + component-d.support-map.v1 (when SUFFICIENT)
      |
      +--> Verify bindings, digests, offsets, policy -> Publish OR Abstain
```

**Key rules you must never break:**
- `protected_digest` (Component A: SHA-256 of canonical JSON of `NormalizedDocument`) **≠** `exact_digest` (Component B: SHA-256 of exact stored UTF-8 chunk text).
- B's `ChunkRecord.char_start` / `char_end` are **page-relative**. E's `Source.span(start, end)` and D's `SupportCitation.start` / `end` are **chunk-relative**.
- E's `Context.attempt` and SupportMap attempt are **1-based** (`1, 2, 3`). D's `RetrievalSnapshot.attempt` is **0-based** (`0, 1, 2`).
- B stores ACL at **`ChunkRecord.metadata.access_control`** using canonical principals (`group:<name>`, `user:<name>`, `role:<name>`). Empty ACL = visible to nobody.
- Composite citation identity is **`(document_id, document_version, chunk_id)`**.

---

## 5. Setting Up the Python Environment

Requirements: **Python 3.11 or 3.12** (tested locally on Python `3.12.10`) and [`uv`](https://docs.astral.sh/uv/).

```powershell
# From repository root:
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install lightweight test & integration dependencies (no PyTorch/Docker needed):
uv pip install --python .\.venv\Scripts\python.exe `
  numpy "psycopg[binary]" pgvector "pypdf==7.4.2" `
  "hypothesis>=6.100" "fastapi>=0.110" "httpx>=0.27" "uvicorn>=0.29" `
  jsonschema "opentelemetry-api>=1.24" "opentelemetry-sdk>=1.24" ruff
```

---

## 6. Running Tests & Offline Demo

```powershell
# Offline end-to-end base RAG demo (no Postgres, no API keys needed):
.\.venv\Scripts\python.exe -m rag_base.demo

# Component B (pure-Python, contracts, adapter, metadata, A drift):
.\.venv\Scripts\python.exe -m pytest --noconftest `
  tests/component_b/test_ingest_delivery.py `
  tests/component_b/test_delivery_adapter.py `
  tests/component_b/test_a_contract_drift.py `
  tests/component_b/test_contracts.py `
  tests/component_b/test_component_a_adapter.py `
  tests/component_b/test_metadata.py -q

# Component C (full suite incl. real B contracts, FastAPI, Hypothesis):
.\.venv\Scripts\python.exe -m pytest tests -q --ignore=tests/component_b --ignore=tests/integration

# Component D (full 8-stage + integration contract suite):
.\.venv\Scripts\python.exe -m pytest component_d/tests -q

# Component E (full orchestration, gateway, grounding, verification suite):
.\.venv\Scripts\python.exe -m unittest discover -s component_e/tests -q

# Cross-component integration suite (A -> B -> C -> D -> E):
.\.venv\Scripts\python.exe -m pytest --noconftest tests/integration -q

# Bytecode check & lint:
.\.venv\Scripts\python.exe -m compileall -q component_a component_b c_retrieval component_d component_e rag_base tests/integration
.\.venv\Scripts\ruff.exe check component_b rag_base
```

---

## 7. Optional / Heavy Dependencies & Infrastructure

- **Component A full suite:** Requires OCR/NLP extras in `component_a/requirements.txt` (`pdfplumber`, `presidio-*`, `spacy`, `en_core_web_lg`, `yara-x`, `python-docx`, `pypdfium2`, `pytesseract`) plus system **Tesseract 5.3.4**.
- **Component B database & embedding tests:** Requires **Docker** + PostgreSQL/pgvector (`paradedb/paradedb:0.28.4-pg17`), migrations `001`–`010`, and `uv sync` (`sentence-transformers`, `transformers`, `torch`).
- **Component E optional extras:** Listed in `component_e/optional.in` (`nemoguardrails`, `onnxruntime`, `tokenizers`).

---

## 8. Current Known Limitations

- **Not production-ready out of the box:** No live LLM provider, semantic query planner, or calibrated NLI verifier is bundled — callers inject them into `BaseHarness` / `ComponentDAssessor`.
- **PostgreSQL/pgvector & packaging wheel tests** have not been executed in the lightweight local `.venv` (no Docker/Postgres or PyTorch installed).
- **Component C refinement rung 3** (tree search) is explicitly unsupported and returns `status_reason="rung_unavailable"`.
- **Component D legacy E mapping tests** emit 6 intentional deprecation `UserWarning`s encouraging callers to use the versioned `AssessmentEnvelope` + `component-d.support-map.v1`.
- **6 B synthetic/eval fixtures** (`eval_*.json`, `handbook_pdf_v2.json`, `table_25_rows.json`) have no canonical A counterpart and remain self-contained with `TENANT_ACME`.
- **Ruff style warnings** exist in `rag_base/` and `component_d/integration_contract.py` (`I001` import sort, `E501` line length, `B008` default `Policy()`).

---

## 9. Suggested Four-Learner Responsibility Split

| Learner | Primary Area | Typical First Tasks |
|---|---|---|
| **Learner 1** | **Component A** (ingestion & protection) | Install `component_a/requirements.txt` + Tesseract, run `component_a/tests`, verify new document formats and redaction rules. |
| **Learner 2** | **Component B** (indexing, storage & search) | Bring up Docker Postgres/pgvector, run migrations `001`–`010`, run DB-backed B tests, golden chunk tests, and `test_packaging.py`. |
| **Learner 3** | **Component C** (retrieval & fusion) | Tune query planning/RRF, test against live Postgres B facade, explore optional FastAPI wrapper or rung 3 refinement. |
| **Learner 4** | **Components D & E** (assessment & orchestration) | Replace demo exact-match verifier with a real/local verifier, inspect `rag_base/harness.py`, keep D↔E offset/attempt contracts tight. |

> **Golden Rule:** Shared contracts (`component-a.delivery/1`, `component-b.search.v1`, `component-c.retrieval.v1`, `component-d.support-map.v1`, `SearchContext`, `PRINCIPAL_PATTERN`) belong to the **whole team** — always discuss before changing any shared interface.

---

## 10. Before Opening a PR to `main`

1. Work on a feature branch (never directly on `main` or the shared integration branch).
2. Run your own component's test suite **and** `tests/integration`.
3. Never commit secrets, `.env` files, or local SQLite databases.
4. Keep changes minimal and scoped to your component — ask before touching another learner's folder.
5. Check `git status` and `git diff` so you understand every line you changed.
