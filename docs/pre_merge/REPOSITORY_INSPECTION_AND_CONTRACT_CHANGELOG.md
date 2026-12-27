# Repository Inspection and Contract Changelog (Updated with Component B)

> Written in plain language for the project coordinator.

---

## A. What Changed Since the Previous Audit?
Running `git fetch --all --prune` revealed major updates across the repo:
- **Component B is now available!** (`origin/component-B` `8027e0f` and `origin/b/integration-fixes` `abe24f4`).
- **Component A moved to v1.1** (`origin/Component-A` `ccba63f`), adding OCR and companion handoff records (`Representation`, `Delivery`, `IntakeNotice`, `Receipt`).
- **Component C moved to `origin/component_C`** (`5c4755a`) and already fixed nullable `page_number`, `block_id`, and `location`!
- **Component E moved to `origin/Component-E`** (`a2425d6`, PR #9), adding real `ComponentC` and `MappedAssessor`/`EvidenceMap` adapters!
- **Component D (`Component-D` `8529dbd`)** remains at **357 passing tests**.

---

## B. What Problems Were Resolved vs. Still Open?
- **Resolved:**
  - Component B is no longer missing!
  - C no longer fabricates page `1` for non-PDF files.
  - E no longer throws away C's full payload (`component_e/retrieval.py` passes the full `RetrievalResultSet`) and already fixed refinement attempt numbering!
  - E now consumes D's `component-d.assessment.v1` envelope (`component_e/assessment.py`)!
- **Top New / Remaining Blockers (6 P0, 7 P1, 4 P2):**
  1. **Principal format mismatch (P0-01):** B requires prefixes like `"group:hr"`; A/C/E use bare names like `"hr"`.
  2. **Component C unrelated Git history (P0-02):** Still needs re-parenting onto `origin/main`.
  3. **Duplicate `component_a/` on B's branch (P0-03):** `b/integration-fixes` has an older v1.0 copy of `component_a/`; merging directly would conflict with A v1.1.
  4. **A v1.1 `Delivery` vs B input (P0-04):** B needs to accept A v1.1's `representation_id` and `Delivery` wrapper.
  5. **B facade vs C `b_adapter.py` (P0-05):** C's adapter needs updating to call B's real `SearchContext` / `SearchResponse` / `ChunkRecord`.
  6. **D `AssessmentEnvelope` vs E `EvidenceMap` (P0-06):** E expects a per-requirement `EvidenceMap` sidecar that D does not emit yet.

---

## C. Open Decisions Requiring Human Approval
- **OD-01:** Standardize on B's prefixed principal format (`group:*`, `user:*`, `role:*`).
- **OD-02:** Canonical `tenant_id` casing (`"TENANT_ACME"` vs `"acme"`).
- **OD-03:** Confirm `origin/b/integration-fixes` as the B branch to merge and drop its stale `component_a/` copy.
- **OD-04:** Target Python version (`3.11` vs `3.12`).
- **OD-05:** Re-parent `origin/component_C` onto `origin/main` and decide its directory path.
- **OD-06:** Finalize `EvidenceMap` shape between D and E, plus `SourceRecord` registry source.
- **OD-07:** Decide whether `conditionally_sufficient` maps to `Outcome.PARTIAL` or `Outcome.ABSTAINED` in E.

---

## D. Recommended Order of Work
1. Approve **OD-01 to OD-07**.
2. Merge **A v1.1** (`origin/Component-A`) into `main`.
3. Update **B** (`origin/b/integration-fixes`): remove stale `component_a/` v1.0 copy, accept A v1.1 `Delivery`, then merge.
4. Re-parent **C** (`origin/component_C`) onto `main`, wire `b_adapter.py` to B's real facade (`SC-02`), add `trace_id`/`permission_scope_hash`/`generation_id`/`exact_digest` (`SC-03`), then merge.
5. Update **D** (`Component-D`): align `CResultItem` (`P1-01`), `attempt >= 0` (`P1-02`), `CitationRef` (`SC-05`), and `EvidenceMap` (`SC-04`), then merge.
6. Update **E** (`origin/Component-E`): principal format (`SC-06`), B `lookup_by_revision` (`SC-05`), and conditional sufficiency policy (`OD-07`), then merge.
7. Run end-to-end A → B → C → D → E integration tests.
