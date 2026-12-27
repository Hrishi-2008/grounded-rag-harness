# Component E — Pre-Merge Implementation Spec (Updated)

> **Branch inspected:** `origin/Component-E` (`a2425d6`, PR #9, merge-base `4fc20b9`)  
> **Directory:** `component_e/`  
> **Status:** Major progress since previous audit — now includes `component_e/retrieval.py` (`ComponentC` adapter), `component_e/assessment.py` (`MappedAssessor` / `EvidenceMap`), `grounding.py`, `runtime.py`, `service.py`, `ingestion.py`, and CI workflow `.github/workflows/component-e.yml`.

---

## 1. What Improved on `origin/Component-E`
- `component_e/retrieval.py` (`ComponentC`) now calls `c_retrieval.retrieve(...)`, passes the **full `RetrievalResultSet`** forward, and correctly maps refinement attempts (`refinement=None` initial, `attempt=context.attempt - 1` retries)!
- `component_e/assessment.py` now validates **`component-d.assessment.v1`** directly (no longer limited to the old mock `Assessment`!).
- Added `grounding.py`, `runtime.py`, `service.py`, `entailment.py`, `comparison.py`, and expanded `sources.py` & `publication.py`.

## 2. Integration Problems Remaining for Component E
- **P0-01 (Principal vocabulary mismatch):** E's `Identity.subjects` accepts bare strings (`"staff"`); B's `SearchContext.principals` requires `^(group|user|role):\S(.*\S)?$`.
- **P0-06 (`EvidenceMap` sidecar agreement):** `component_e/assessment.py` raises `MISSING_EVIDENCE_MAP` on `"sufficient"` unless D supplies an `EvidenceMap` containing `request_id`, `attempt`, `question`, `authoritative`, `complete`, `representation_id`, `binding`, and `required_terms`. Must be jointly finalized with D under **OD-06**.
- **P1-04 (Duplicate `chunk_id` check in `retrieval.py`):** `len(set(refs)) != len(refs)` rejects responses if two versions ever share a `chunk_id`.
- **P1-05 (`tenant_id` casing):** Align with **OD-02**.
- **P1-07 (Citation revalidation via B):** Wire `sources.resolve()` directly to B's `lookup_by_revision` (`component-b.lookup.v1`) + `ChunkOrigin` (`exact_digest`).
- **OD-07 (`conditionally_sufficient` handling):** Currently `adapt_assessment` maps `conditionally_sufficient`, conflicts, and `analysis_incomplete` to `Assessment("insufficient")`. Confirm whether production should use `Outcome.PARTIAL` or stay `Outcome.ABSTAINED`.

## 3. Required Implementation Changes

| Change ID | Priority | File | Required Behaviour |
| :--- | :--- | :--- | :--- |
| **E-01** | P0 | `component_e/contracts.py` & `retrieval.py` | Validate/format canonical prefixed principals (`group:*`, `user:*`, `role:*`) per **OD-01** when constructing `Identity` / calling C & B. |
| **E-02** | P0 | `component_e/assessment.py` | Finalize `EvidenceMap` / **SC-04** contract jointly with D (**OD-06**) so real D envelopes bind cleanly without manual test stubs. |
| **E-03** | P1 | `component_e/retrieval.py` | Check uniqueness by `(item.document_id, item.document_version, item.chunk_id)` instead of `chunk_id` alone (`P1-04`). |
| **E-04** | P1 | `component_e/sources.py` | Wire source lookup adapter to B's `lookup_by_revision` (`component-b.lookup.v1`) and verify against `ChunkOrigin.exact_digest` & `SC-05` (`page_number: int \| None` for non-PDF). |
| **E-05** | P1 | `component_e/assessment.py` | Apply approved **OD-07** policy for `conditionally_sufficient` (`Outcome.PARTIAL` vs `Outcome.ABSTAINED`). |

## 4. Verification
```powershell
python -m unittest discover -s component_e/tests -v
```
Add integration tests exercising: C (`origin/component_C`) → E (`retrieval.py`) → D (`Component-D`) → E (`assessment.py`) + B (`lookup_by_revision`) citation revalidation.

## 5. Explicit Restrictions
Do **not** modify `component_a/`, `component_b/`, `c_retrieval/`, or `component_d/`.
