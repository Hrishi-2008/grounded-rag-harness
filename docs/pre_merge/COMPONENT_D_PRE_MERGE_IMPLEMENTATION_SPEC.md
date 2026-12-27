# Component D — Pre-Merge Implementation Spec (Updated)

> **Branch inspected:** `Component-D` (`8529dbd`, merge-base `4fc20b9`, up to date with `origin/Component-D`)  
> **Directory:** `component_d/`  
> **Status:** Complete 8-stage pipeline, optimization runtime, observability, proposed versioned wire contracts (`integration_contract.py` + `schemas/*.json`), and **357 passed, 6 warnings in 4.88s (verified live)**.

---

## 1. Component Overview
Component D transforms retrieved candidate chunks into a compact, traceable, conflict-aware, and sufficiency-assessed evidence package (`EvidencePackage` / `AssessmentEnvelope` / `DecisionProjection`) for Component E.

## 2. Integration Problems Affecting Component D
- **P0-06 (`EvidenceMap` sidecar required by E):** E's updated `component_e/assessment.py` (`MappedAssessor`) consumes `component-d.assessment.v1`, **but** raises `MISSING_EVIDENCE_MAP` when `evidence_status == "sufficient"` unless D also provides a trusted `EvidenceMap` binding `request_id`, `attempt`, `question`, `authoritative`, `complete`, per-requirement `citations` (with `representation_id`, `binding`), and `required_terms`.
- **P1-01 (`CResultItem` mismatch with updated C):** C (`origin/component_C`) now emits `page_number: int | None`, `block_id: str | None`, and `location: dict | None`. D's `component_d/integration_contract.py` (`CResultItem`) still requires `page_number: int` (non-null) and uses `extra="forbid"`, so it will **reject** C's updated payloads!
- **P1-02 (`RetrievalSnapshot.attempt` bound):** `RetrievalSnapshot.attempt` enforces `ge=1`, conflicting with initial retrieval (`attempt=0` / `refinement=None`).
- **P1-06 (New SC-03 fields):** Accept optional `trace_id`, `permission_scope_hash`, `generation_id`, `exact_digest`, `page_start`/`page_end`.
- **P1-08 (`document_version` in `adapters.py`):** `from_component_c_dict` still defaults `None` `document_version` to `"unknown"` (inconsistent with Stage 1).

## 3. Required Implementation Changes

| Change ID | Priority | File | Required Behaviour |
| :--- | :--- | :--- | :--- |
| **D-01** | P1 | `component_d/integration_contract.py` | Update `CResultItem`: `page_number: int \| None`; add optional `block_id: str \| None`, `location: dict \| None`, `generation_id: str \| None`, `exact_digest: str \| None`, `page_start: int \| None`, `page_end: int \| None` (**SC-03**). |
| **D-02** | P1 | `component_d/integration_contract.py` | Update `CRetrievalResult` with optional `schema_version`, `trace_id`, `permission_scope_hash`; change `RetrievalSnapshot.attempt` to `ge=0` (**SC-07**). |
| **D-03** | P0 | `component_d/contracts.py` & `integration_contract.py` | Extend `CitationRef` to **SC-05** (`generation_id`, `representation_id`, `page_start`/`page_end`, `location`, `source_block_ids`, `exact_digest`, `char_start`/`char_end`, `cell`). |
| **D-04** | P0 | `component_d/integration_contract.py` (or new sidecar helper) | Once **OD-06** is agreed with E, emit the per-requirement `EvidenceMap` payload expected by `component_e/assessment.py`. |
| **D-05** | P1 | `component_d/adapters.py` | Align `from_component_c_dict` `document_version` validation with Stage 1 (reject missing/`None`/blank). |
| **D-06** | P1 | `component_d/export_contract_schemas.py` | Re-export `component_d/schemas/*.json` after D-01..D-04. |

## 4. Verification
```powershell
.\.venv\Scripts\python.exe -m pytest component_d/tests -q
```
Add tests validating C's updated `page_number=None` + `block_id` + `location` payload through `RetrievalSnapshot` and `assess_component_c`, plus `EvidenceMap` emission once OD-06 is approved.

## 5. Explicit Restrictions
Do **not** modify `component_a/`, `component_b/`, `c_retrieval/`, or `component_e/`.
