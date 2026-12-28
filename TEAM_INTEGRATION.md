# Component C (`c_retrieval`) — Team Integration Guide

This guide shows each member of the **Grounded RAG Harness** team (Platform/Gateway, Components **B**, **D**, **E**, and Roles **6**, **7**, **9**) exactly how to plug into **Component C: Query Understanding and Permission-Filtered Hybrid Retrieval**.

---

## 1. Quick Start & Dependencies

Core `c_retrieval` uses **Python 3.10+ standard library only**—importing and calling `retrieve()` in-process adds **zero** third-party runtime dependencies to your component.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt        # pytest + hypothesis (for running tests)
pip install -r requirements-optional.txt   # ONLY needed if using FastAPI or OpenTelemetry wrappers
python -m pytest -q                        # verifies all 90 tests pass
```

### Component Boundary (What C Owns vs. Does Not Own)
- **C owns:** Request validation, deterministic query normalization/classification, retrieval strategy planning (`"keyword"` vs. `"hybrid"`), permission filter construction from platform `Identity`, concurrent BM25 + vector search execution, deterministic Reciprocal Rank Fusion (`rrf_k=60`), round-robin sub-query merging, restricted `parent_id` masking, stateless bounded refinement (`attempt 1` widen, `attempt 2` gap reformulation), and zero-text request telemetry.
- **C never does:** Mint `Identity` from user input, build/store embeddings or indexes (owned by **B**), rerank or judge evidence sufficiency (owned by **D**), call LLMs or manage global retry loops (owned by **E**).
- **Never-raising guarantee:** `retrieve(request, kb, config)` **never raises** unhandled exceptions—every validation, timeout, or backend failure returns `RetrievalResultSet(status="error", error=ErrorInfo(...))`.

---

## 2. For Platform / API Gateway Owner (Constructing `Identity`)

Component C enforces strict tenant and subject isolation, trusting **only** the `Identity` object constructed by the upstream platform boundary (never user query text or request body fields).

### Option A: In-Process Python Call
```python
from c_retrieval import Identity

# Created by your AuthN/AuthZ middleware — NEVER from user-controlled query/body fields
identity = Identity(
    user_id="alice",
    tenant_id="acme",
    subjects=frozenset({"staff", "engineering"}),  # non-empty frozenset of authorized roles/groups
)
```
*(If `identity` is `None`, or `user_id`, `tenant_id`, or `subjects` is empty, `retrieve()` immediately returns `status="error"`, `error.code="missing_identity"`, `retryable=False` without calling Component B.)*

### Option B: Optional FastAPI Service (`c_retrieval/http_app.py`)
If deploying Component C over HTTP:
```python
from c_retrieval.http_app import create_app

# Default `header_identity_provider` reads gateway-injected headers:
#   X-Platform-User-Id: alice
#   X-Platform-Tenant-Id: acme
#   X-Platform-Subjects: staff,engineering
# Or pass your own `identity_provider(fastapi_request) -> Identity | None` callable:
app = create_app(kb=b_kb, identity_provider=my_gateway_identity_extractor)
```
> **Security & Vocabulary Alignment Note (Component A ↔ Component B ↔ Platform):**
> - Component B maps Component A's `access_context.allowed_groups` to `chunk.access_control`.
> - Because `AccessFilter` performs **exact string equality** on `tenant_id` and **exact set intersection** between `chunk.access_control` and `Identity.subjects`, the Platform / API Gateway **must** emit the exact same `tenant_id` format (e.g. settle `"TENANT_ACME"` vs. `"acme"`) and exact same group/subject names (e.g. settle `"all-employees"` vs. `"staff"`) that upstream ingestion passes into Component A.
> - In HTTP mode, the API Gateway must strip incoming client `X-Platform-*` headers before injecting verified ones. `POST /retrieve` strictly rejects (`HTTP 422`) any JSON body containing `identity`, `user_id`, `tenant_id`, `roles`, or `subjects`.

---

## 3. For Component B Owner (Plugging in the Searchable Knowledge Base)

Component C talks to Component B through the 3-method `SearchableKB` protocol (`c_retrieval/kb.py`). You can either wrap your existing class with **`ComponentBAdapter`** (recommended—requires zero imports from `c_retrieval` inside B's repo) or implement `SearchableKB` directly.

### Required Security Rules Inside Component B
1. **Filter inside the index before `top_k`:** A chunk is visible **if and only if** `chunk.tenant_id == tenant_id` **AND** `bool(set(chunk.access_control) & set(subjects))`. Never filter post-`top_k` (otherwise high-scoring unauthorized chunks crowd out authorized results).
2. **Empty `access_control` denies everyone:** A chunk with `access_control = []` must never be visible to any user.
3. **Preserve provenance, non-PDF positions & hierarchy from Component A v1.0:** Store `document_id`, `document_version`, `page_number` (`int >= 1` for PDFs; `None`/`null` for DOCX, TXT, CSV, and HTML—never default missing pages to `1`), `block_id` (`str | None`), `location` (`{"kind": "page" | "lines" | "paragraphs" | "rows" | "html_element", "start": int | None, "end": int | None, "ref": str | None}`), `parent_id` (if nested), `section_path` (list/tuple of headings), `metadata`, and `provenance`. `ComponentBAdapter` preserves `page_number=None` and passes `block_id` and `location` (dict or Pydantic `Location`) straight through to `ResultItem`.

### Plugging B In via `ComponentBAdapter` (`c_retrieval/adapters/b_adapter.py`)
All assumptions about B's method names, filter argument shape, search hit format, and chunk record fields live in **one place**: `BAdapterAssumptions`.

By default, `ComponentBAdapter` expects synchronous methods:
- `keyword_search(query: str, access_filter: dict, top_k: int)` → best-first list of `(chunk_id, score)` tuples, `{"chunk_id": ..., "score": ...}` dicts, or `.chunk_id`/`.score` objects (where `access_filter = {"tenant_id": str, "subjects": frozenset[str]}`).
- `vector_search(query: str, access_filter: dict, top_k: int)` → same best-first hit sequence.
- `get_chunks(chunk_ids: list[str], access_filter: dict)` → `list[dict]` or `dict[chunk_id, dict]` of chunk records.

If your method names or filter/return shapes differ, configure `BAdapterAssumptions` without editing C's pipeline:

```python
from c_retrieval import BAdapterAssumptions, ComponentBAdapter

kb = ComponentBAdapter(
    my_b_index,
    assumptions=BAdapterAssumptions(
        keyword_method="bm25_search",          # default: "keyword_search"
        vector_method="dense_search",          # default: "vector_search"
        get_chunks_method="fetch_by_ids",      # default: "get_chunks"
        format_filter=lambda f: {"tenant": f.tenant_id, "roles": list(f.subjects)},
    ),
)
```

### Verify Your Index With C's Conformance Test Suite
Expose a factory `build_kb(raw_records, fail=(), delay_ms=None) -> SearchableKB` and run Component C's 28-test conformance suite (`P1–P5` permissions, `F1–F4` fusion, `E1–E5` degradation/timeouts, `C1–C2` contract) directly against your live index:

```bash
C_RETRIEVAL_EXTERNAL_KB="your_b_package.conformance:build_kb" python -m pytest tests/test_kb_conformance.py -v
```

---

## 4. For Component D Owner (Consuming `RetrievalResultSet`)

Call `result.to_dict()` (or inspect the `RetrievalResultSet` and `ResultItem` dataclasses directly) to feed your cross-encoder reranker, token packer, and evidence sufficiency classifier.

### Example `result.to_dict()` Output
```json
{
  "query_id": "req-1",
  "original_query": "How many sick days do I get?",
  "retrieval_strategy": "hybrid",
  "status": "completed",
  "status_reason": null,
  "warnings": [],
  "results": [
    {
      "chunk_id": "L2-SICK",
      "document_id": "DOC001",
      "document_version": "v2",
      "text": "Sick leave: Employees may take up to 10 days of paid sick leave per year with a medical certificate.",
      "page_number": 5,
      "block_id": "p5-b2",
      "location": {"kind": "page", "start": 5, "end": 5, "ref": null},
      "parent_id": "L2-P1",
      "section_path": ["Leave Policy", "Leave types", "Sick leave"],
      "sub_query_ids": ["q1"],
      "vector_score": 0.6164,
      "keyword_score": 4.4252,
      "fused_rank": 1,
      "provenance": {"source_type": "pdf"},
      "metadata": {"document_type": "policy", "trust_level": "approved"}
    }
  ],
  "error": null
}
```

### Key Guarantees & Edge Cases Component D Should Handle
- **`retrieval_strategy`:** Always lowercase `"hybrid"` or `"keyword"`.
- **`status` values:**
  - `"completed"` — `results` has `>= 1` authorized chunks ranked `1..N` by `fused_rank`.
  - `"empty"` — `results` is `[]` (no authorized chunks matched).
  - `"exhausted"` — refinement stopped (`status_reason` is `"deadline"`, `"attempt_limit"`, `"rung_unavailable"`, or `"no_new_evidence"`).
  - `"error"` — `error` is `{"code": str, "message": str, "retryable": bool}` (`missing_identity`, `invalid_query`, `invalid_budget` are non-retryable; `backend_timeout`, `backend_failure` are retryable).
- **Nullable engine scores:** `vector_score` is `None` when `retrieval_strategy == "keyword"`, when `"degraded:keyword_only"` is in `warnings`, or when only BM25 matched that chunk. `keyword_score` is `None` when only vector search matched or `"degraded:vector_only"` is in `warnings`. Never sum raw `keyword_score` and `vector_score` (different scales).
- **Optional `page_number` + `block_id` and `location` (Component A v1.0 alignment):** Only PDF chunks carry an integer `page_number >= 1`. DOCX, TXT, CSV, and HTML chunks have `"page_number": null` and carry their citation position in `"block_id"` (e.g. `"s1-b1"`) and `"location"` (`{"kind": "paragraphs" | "lines" | "rows" | "html_element", "start": ..., "end": ..., "ref": ...}`).
- **Parent ACL safety:** If a chunk's parent is restricted for the requesting user, Component C has already masked `parent_id` to `null` (`None`).
- **Document versions (`Config.latest_version_only`):** By default (`Config(latest_version_only=False)`), Component C returns whatever authorized versions Component B makes searchable (e.g., if B only indexes the latest revision, only the latest is returned; if B retains historical versions, D can inspect `document_version` and `metadata["trust_level"]`). If the team settles on suppressing superseded/older revisions inside C as well, pass `Config(latest_version_only=True)` to filter out `trust_level == "superseded"` and lower `v<N>` versions per `document_id`.
- **Contract Governance Note:** `query_id`, `retrieval_strategy`, `status`, and core item fields match the Team Guide Section 7.3 example. `original_query`, `status_reason`, `warnings`, `sub_query_ids`, `section_path`, `error`, `document_version`, `parent_id`, `block_id`, and `location` are **PROPOSALS pending joint approval by B, D, E, and Role 6** (see `c_retrieval/contract.py`; note Component D's snapshot schema `RetrievalSnapshot.json` will also need updating to accept `page_number: int | null`, `block_id`, and `location`).

---

## 5. For Component E Owner (Driving Budgets & Bounded Retrieval Refinement)

Component C is **100% stateless** across calls. Component E owns the retry loop, remaining latency budget, `seen_chunk_ids` accumulator, and final generate vs. abstain decision.

### Copy-Paste Orchestration Loop (`examples/controller_loop.py` pattern)
```python
from c_retrieval import Budget, Config, Identity, Refinement, RetrievalRequest, retrieve

def retrieve_with_refinement(
    query: str,
    identity: Identity,
    kb,
    assess_evidence_fn,        # Component D: fn(query, accumulated_results) -> (status, missing_info_list)
    request_id: str = "req-001",
    trace_id: str = "trace-001",
    total_deadline_ms: int = 1500,
    max_chunks: int = 30,
):
    config = Config()  # max_refinement_attempts=2 (attempt 1: widen 2x; attempt 2: reformulate gaps)
    seen_ids: set[str] = set()
    accumulated = []
    missing_info: tuple[str, ...] = ()
    attempt = 0

    while True:
        ref = Refinement(attempt, missing_info, frozenset(seen_ids)) if attempt > 0 else None
        req = RetrievalRequest(
            request_id=request_id,
            trace_id=trace_id,
            query=query,
            identity=identity,
            budget=Budget(deadline_ms=total_deadline_ms, max_chunks=max_chunks),
            refinement=ref,
        )
        res = retrieve(req, kb, config)

        if res.status == "error":
            # Check `res.error.retryable` (`backend_timeout` / `backend_failure` are True)
            return "error", accumulated, res

        if res.status in ("exhausted", "empty") and attempt > 0:
            # Stop reasons: "deadline", "attempt_limit", "rung_unavailable", "no_new_evidence"
            return "abstain", accumulated, res

        seen_ids.update(r.chunk_id for r in res.results)
        accumulated.extend(res.results)

        # Hand accumulated candidate chunks to Component D
        d_status, gaps = assess_evidence_fn(query, accumulated)
        if d_status in ("sufficient", "partial"):
            return d_status, accumulated, res


        # d_status == "insufficient" -> ask C for next bounded refinement rung
        missing_info = tuple(gaps)
        attempt += 1
```

---

## 6. For Roles 6, 7, and 9 (Contracts, Evaluation & Observability)

### Role 6 — Architecture & Interface Coordinator
- Local contract validator: `c_retrieval.contract.validate_result_dict(payload) -> list[str]` (returns `[]` when valid).
- Proposed fields are explicitly enumerated in `c_retrieval.contract.PROPOSED_TOP_FIELDS` and `PROPOSED_ITEM_FIELDS` so we can promote or adjust them once shared schemas land in the team repository.

### Role 7 — Testing & Evaluation Engineer
Pass your official labelled query dataset (`JSON` array of `{"query": str, "user": str, "gold_chunk_ids": list[str]}`) to `evaluation/run_eval.py` to compare **Variant A** (fixed-size chunks + vector only), **Variant B** (section chunks + hybrid), and **Variant C** (Variant B + decomposition & reformulation) on `Recall@5`, `MRR`, `p50` latency, and `p95` latency:

```bash
python evaluation/run_eval.py \
  --dataset path/to/role7_labelled_queries.json \
  --kb path/to/chunks.json \
  --identities path/to/identities.json \
  --json-out eval_report.json
```
*(Note: `evaluation/smoke_dataset.json` is stamped `SMOKE TEST ONLY` and exists solely to verify script mechanics.)*

### Role 9 — DevOps & Observability
- **Structured JSON Logs (Zero Dependencies):** Configure Python logger `"c_retrieval"` at `INFO` level. Every `retrieve()` call emits one JSON line containing `request_id`, `trace_id`, `tenant_id`, 8-char SHA-256 `user_hash` / `query_hash` / `filter_hash`, `query_len`, `timings_ms`, `counts`, `status`, `warnings`, and `error_code`—**never** raw query or chunk text.
- **OpenTelemetry Spans (Optional):** Wrap `tracing.emit()` at startup using `OtelTraceAdapter`:
  ```python
  from c_retrieval.otel import OtelTraceAdapter

  otel_adapter = OtelTraceAdapter().install()  # exports sanitized `c_retrieval.retrieve` spans
  ```
