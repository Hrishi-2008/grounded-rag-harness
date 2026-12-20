# Component C: Query Understanding and Retrieval

Python 3.10+. Core `c_retrieval` is 100% Python standard library at runtime. `pytest` + `hypothesis` for tests; optional `fastapi`/`uvicorn` and `opentelemetry-api` wrappers in `requirements-optional.txt`.

> **Teammates (Platform, Components B, D, E, and Roles 6–9):** See [TEAM_INTEGRATION.md](TEAM_INTEGRATION.md) for copy-paste integration code, schemas, adapter hooks, and conformance/evaluation commands.

## Setup
    python3 -m venv .venv
    source .venv/bin/activate        # Windows: .venv\Scripts\activate
    pip install -r requirements-dev.txt
    pip install -r requirements-optional.txt   # only if using FastAPI / OpenTelemetry wrappers

## Run the tests
    python -m pytest -q
    python -m pytest tests/test_properties.py -q          # Hypothesis property tests (RRF + permission invariants)
    python -m pytest tests/test_kb_conformance.py -q      # SearchableKB conformance suite
    python -m pytest tests/test_optional_wrappers.py -q   # FastAPI & OpenTelemetry wrapper tests

## Run the evaluation harness (Phase 4)
Pass Role 7's labelled query JSON (`[{"query": "...", "user": "alice", "gold_chunk_ids": ["..."]}]`) via `--dataset`:

    python evaluation/run_eval.py --dataset path/to/role7_queries.json

To verify the runner mechanics on the synthetic smoke fixture (**SMOKE TEST ONLY — never use to justify decisions**):

    python evaluation/run_eval.py --dataset evaluation/smoke_dataset.json

Reported metrics across **Variant A** (fixed-size chunks + vector only), **Variant B** (section chunks + hybrid), and **Variant C** (Variant B + decomposition & bounded reformulation): `Recall@5`, `MRR`, `p50` latency (ms), and `p95` latency (ms).

## Optional Phase 5 Wrappers (FastAPI & OpenTelemetry)
Core `import c_retrieval` never loads third-party modules. Opt in explicitly when deploying over HTTP or OpenTelemetry:

### 1. FastAPI Service Wrapper (`c_retrieval/http_app.py`)
`Identity` is extracted exclusively by `identity_provider` from trusted platform/gateway headers (`X-Platform-User-Id`, `X-Platform-Tenant-Id`, `X-Platform-Subjects`); request bodies strictly reject `identity`, `user_id`, `tenant_id`, `roles`, and `subjects` (`422`).

    uvicorn c_retrieval.http_app:build_demo_app --factory --port 8000

Or embed with Component B's KB in Python:

    from c_retrieval.http_app import create_app
    app = create_app(kb)

### 2. OpenTelemetry Trace Adapter (`c_retrieval/otel.py`)
Wraps `c_retrieval.tracing.emit()` and exports `c_retrieval.retrieve` spans containing only sanitized IDs, 8-char SHA-256 hashes, counts, lengths, and step timings—never raw query text, raw user/subject strings, or chunk text:

    from c_retrieval.otel import OtelTraceAdapter
    with OtelTraceAdapter():
        result = retrieve(request, kb)

## Try it from the terminal
    python -m c_retrieval.cli --user alice --query "How many leave days do contract staff get?"
    python -m c_retrieval.cli --user eve --query "compensatory leave on-call rotation" --trace
    python -m c_retrieval.cli --user alice --query "approval timeline reimbursement" --attempt 1 --missing "approval timeline" --seen R-P
    python -m c_retrieval.cli --user alice --query "annual leave" --json

## See how E drives the retry loop
    python examples/controller_loop.py

## Use it from Python (what D and E will do)
    from c_retrieval import retrieve, RetrievalRequest, Identity, Budget
    result = retrieve(request, kb)          # never raises; check result.status
    payload = result.to_dict()              # RetrievalResultSet output dict (see Contract Status below)

## Output Contract Status (Aligned vs. Proposals)
- **Aligned with Team Guide (Section 7.3 example):**
  - Top-level: `query_id`, `retrieval_strategy` (emitted in lowercase: `"hybrid"` or `"keyword"`; internal `RetrievalPlan.strategy` constants stay uppercase `"HYBRID"` / `"KEYWORD"`), `results`, `status`.
  - Result item: `chunk_id`, `document_id`, `text`, `page_number`, `vector_score`, `keyword_score`, `fused_rank`, `provenance`, `metadata`.
- **PROPOSALS Pending Approval by Components B, D, E, and Role 6 (NOT Final):**
  - Top-level proposed extensions: `original_query`, `status_reason`, `warnings`, `error`.
  - Result-item proposed extensions: `sub_query_ids`, `section_path` (plus `document_version` and `parent_id`).
  - Shared team schema location is not yet finalized; `c_retrieval/contract.py` serves as the local contract check until Role 6 / Role 9 publishes the shared schema package.

## Plug in Component B (`ComponentBAdapter` & Conformance Suite)
Component B's real Python API is currently **UNKNOWN**. Wrap B's backend object with `ComponentBAdapter` (`c_retrieval/adapters/b_adapter.py`), which isolates every assumption in `BAdapterAssumptions` (and the three helper functions directly above it) so any shape change only modifies one file:
- **Assumed call model:** Synchronous `keyword_search(query, filter_dict, top_k)`, `vector_search(query, filter_dict, top_k)`, and `get_chunks(chunk_ids, filter_dict)`.
- **Assumed search return shape:** Best-first sequence of `(chunk_id, score)` 2-tuples, `{"chunk_id": ..., "score": ...}` dicts, or objects with `.chunk_id` and `.score`.
- **Permission pushdown:** B must apply `tenant_id` + `subjects` (`access_control`) filtering inside the index before `top-k`; `ComponentBAdapter.get_chunks` also applies `is_visible` as a fail-closed defense-in-depth check (missing/empty `access_control` is visible to nobody).
- **Assumed hierarchy fields:** `parent_id` (defaults to `None` if absent) and `section_path` (defaults to `()` if absent).

Usage:

    from c_retrieval import ComponentBAdapter, BAdapterAssumptions, retrieve
    kb = ComponentBAdapter(b_backend)       # override BAdapterAssumptions(...) if B's method/payload shape differs
    result = retrieve(request, kb)

Run the conformance suite against Component B's live factory:

    C_RETRIEVAL_EXTERNAL_KB="b_pkg.module:build_kb" python -m pytest tests/test_kb_conformance.py -q

## Layout
    c_retrieval/           validation, query, planning, security, search, fusion, assembly, refinement, tracing, pipeline, cli
    c_retrieval/adapters/  b_adapter.py (thin SearchableKB wrapper isolating all Component B assumptions)
    c_retrieval/http_app.py  optional FastAPI HTTP wrapper around retrieve()
    c_retrieval/otel.py      optional OpenTelemetry span adapter around tracing.emit()
    evaluation/            run_eval.py (--dataset runner comparing Variants A, B, C), smoke_dataset.json (SMOKE TEST ONLY)
    mocks/                 mock_kb.json (26 chunks), identities.json (5 users)
    examples/              controller_loop.py (sketch of Component E calling C)
    tests/                 85 tests across permissions, fusion, planning, refinement, errors/contract, KB conformance, Hypothesis properties, evaluation, and optional wrappers
