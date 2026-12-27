# Master Integration and Pre-Merge Action Plan

> **Project:** `grounded-rag-harness`  
> **Companion document:** [MASTER_COMPONENT_INPUT_OUTPUT_CONTRACTS.md](MASTER_COMPONENT_INPUT_OUTPUT_CONTRACTS.md)  
> **Date:** 2026-12-27  
> **Latest refs verified:** `origin/main` (`1fcf4b5`), `origin/Component-A` (`ccba63f`), `origin/b/integration-fixes` (`66ab8af`), `origin/component_C` (`5c4755a`), `Component-D` (`8529dbd`), `origin/Component-E` (`a2425d6`).

---

## 1. Verified Audit Summary
All five components now exist in the repository:
- **6 P0 blockers:** `P0-01` (principal prefix mismatch), `P0-02` (C unrelated Git history), `P0-03` (B branch bundles stale `component_a/` v1.0), `P0-04` (A v1.1 `Delivery` vs B v1.0 input adapter), `P0-05` (B real facade vs C `b_adapter.py`), `P0-06` (D `AssessmentEnvelope` vs E `EvidenceMap` sidecar).
- **7 P1 items:** `P1-01` (D `CResultItem` rejects C's nullable `page_number`, `block_id`, `location`), `P1-02` (D `RetrievalSnapshot.attempt >= 1` vs initial `0`), `P1-03` (A Python `<3.12` pin vs `.venv` `3.12.10`), `P1-04` (E `retrieval.py` duplicate check keys only on `chunk_id`), `P1-05` (`tenant_id` casing), `P1-06` (C missing `trace_id`/`permission_scope_hash`/`generation_id`/`exact_digest`), `P1-07` (wiring B's `get_parent`/`get_origins`/`lookup_by_revision`).
- **4 P2 items:** `P2-01` (duplicate `Identity` dataclasses in C & E), `P2-02` (C uppercase internal vs lowercase wire strategy), `P2-03` (ratify C `PROPOSED_*` fields), `P2-04` (C repo-root layout).

**Important verified nuance:** `component_b/adapters/component_a.py` (`resolve_access_control`) **already prefixes** A's `allowed_groups` with `group:`, whereas `SearchContext.principals` strictly requires pre-prefixed canonical principals (`^(group|user|role):\S(.*\S)?$`) at search time.

---

## 2. Owner Responsibility Matrix

| Component | Owner Responsibilities | Required Changes | Dependencies | Completion Evidence |
| :--- | :--- | :--- | :--- | :--- |
| **A** | Intake, OCR, scan, redaction, v1.1 handoff | Document/enforce canonical principals (OD-01), align `tenant_id` (OD-02), confirm Python version (OD-04), merge first | OD-01, OD-02, OD-04 | `component_a/tests` pass + regenerated `contracts/` |
| **B** | Chunking, `ChunkOrigin`, embeddings, Postgres facade | Drop stale `component_a/` v1.0 copy (OD-03), accept A v1.1 `Delivery` + emit `Receipt` (SC-01), keep facade authoritative (SC-02) | A v1.1 merged, OD-01..03 | `uv run pytest` pass incl. `test_public_contract.py` & `test_facade.py` |
| **C** | Query planning, hybrid search, RRF, refinement | Re-parent onto `origin/main` (OD-05), adapt `b_adapter.py` to B's real facade (SC-02), add `trace_id`/`permission_scope_hash`/`generation_id`/`exact_digest` (SC-03) | OD-01, OD-05, B facade | `pytest` pass incl. tests against B's `contracts/fixtures/b_facade/v1/*.json` |
| **D** | 8-stage assessment, optimization, packaging | Update `CResultItem` (P1-01), `RetrievalSnapshot.attempt >= 0` (P1-02), `CitationRef` (SC-05), emit `EvidenceMap` (OD-06), strict `document_version` in `adapters.py` | OD-06, SC-03 | `pytest component_d/tests` pass + re-exported `schemas/*.json` |
| **E** | Orchestration, grounding, verification, publication | Canonical principals (OD-01), finalize `EvidenceMap` with D (OD-06), key dedup check on `(doc, version, chunk)` (P1-04), wire `sources.py` to B `lookup_by_revision`, decide `conditionally_sufficient` (OD-07) | OD-01, OD-06, OD-07, B lookup | `unittest` pass + C→E→D→E integration test |

---

## 3. Open Integration Decisions (Human Approval Required)

| ID | Problem | Options | Recommended | Can work proceed before approval? |
| :--- | :--- | :--- | :--- | :--- |
| **OD-01** | Principal prefix format | (a) Canonical `group:\|user:\|role:*` everywhere; (b) Bare strings | **(a)** — B already enforces it cleanly and prevents group/user collisions | No for search wiring |
| **OD-02** | `tenant_id` casing | (a) Lowercase canonical (`"acme"`); (b) Exact-case passthrough | **(a)** lowercase trim | Yes (isolated in config/samples) |
| **OD-03** | B branch & stale `component_a/` | (a) Use `origin/b/integration-fixes` and drop its `component_a/` copy; (b) Use `origin/component-B` | **(a)** — includes migrations `008`/`009`, `ChunkOrigin`, and rollover | Yes |
| **OD-04** | Python version | (a) Standardize on 3.11; (b) Test & relax A to `<3.13` | Confirm A's `yara-x`/`spacy` wheels on 3.12 first; otherwise **(a)** | Yes for B/C/D/E |
| **OD-05** | C unrelated Git history & layout | (a) Re-parent commits onto `main`; (b) Copy files into new branch off `main`; (c) `--allow-unrelated-histories` | **(b)** cleanest if history isn't required; **(a)** if commit history matters. Avoid **(c)**. | Yes for adapter dev |
| **OD-06** | `EvidenceMap` & `SourceRecord` | (a) D emits `EvidenceMap` sidecar matching E; (b) Embed inside SC-04 v2 | **(a)** minimally invasive | No for D↔E wiring |
| **OD-07** | E `conditionally_sufficient` | (a) Map to `Outcome.PARTIAL`; (b) Keep `Outcome.ABSTAINED` | **(a)** for partial answers with explicit caveats, **(b)** for high-risk domains | Yes |

---

## 4. Git History & Safe Integration Strategy
- **Backup first:** Tag or keep existing remote branches (`origin/component-B`, `origin/b/integration-fixes`, `origin/component_C`, etc.) untouched before any re-parenting or merge.
- **Main is now ahead:** `origin/main` (`1fcf4b5`) includes `docs/pre_merge/`. Every owner should pull/rebase or merge `origin/main` carefully before opening final PRs.
- **Component C:** Do **not** run `git merge --allow-unrelated-histories`. Either create a fresh branch from `origin/main` and import `c_retrieval/` (keeping root `.gitignore`/`README.md` clean), or re-parent commits cleanly.
- **Merge order (one component at a time, testing after each merge):**
  1. `origin/Component-A` (`ccba63f`) → `main`
  2. `origin/b/integration-fixes` (`66ab8af`, minus stale `component_a/`) → `main`
  3. Re-parented `component_C` → `main`
  4. `Component-D` (`8529dbd` + alignment fixes) → `main`
  5. `origin/Component-E` (`a2425d6` + alignment fixes) → `main`
- **Recovery:** If a merge breaks tests, revert that single merge commit (`git revert -m 1 <merge-sha>`) rather than force-pushing `main`.

---

## 5. Pre-Merge Checklists (Per Component)
For **each** of A, B, C, D, and E before merging into `main`:
- [ ] All assigned P0/P1 changes complete.
- [ ] Conforms to agreed SC-01..SC-07 schemas.
- [ ] Unit & contract tests passing in component's environment.
- [ ] Python version & dependency compatibility verified.
- [ ] Branch cleanly based on `origin/main` with **no unintended edits** outside its own component folder.
- [ ] Owner sign-off recorded on PR.

---

## 6. End-to-End Integration Test Plan
1. **A → B:** Ingest all synthetic docs (PDF, scanned PDF, DOCX, TXT, CSV, HTML, redacted DOCX) as v1.1 `Delivery`, verify `Receipt(status="activated")` and duplicate idempotency (`status="duplicate"`).
2. **B → C:** Run C's `ComponentBAdapter` against B's live facade (or `contracts/fixtures/b_facade/v1/*.json`), verifying pre-`top_k` ACL filtering, cross-tenant denial, empty ACL denial, and `page_number=None` non-PDF handling.
3. **C → D:** Pass C's full `RetrievalResult` (incl. `page_number=None`, `block_id`, `location`, multiple versions `v1`/`v2`) into `assess_component_c`, verifying no silent drops or fabricated fields.
4. **D → E:** Pass D's `AssessmentEnvelope` + `EvidenceMap` into `MappedAssessor`, verifying `sufficient`, `conditionally_sufficient` (per OD-07), `insufficient`, and `processing_status="error"` (`Outcome.FAILED`).
5. **E → C refinement:** Verify initial `refinement=None`, widened `attempt=1`, reformulated `attempt=2`, deadline expiration, and `no_new_evidence` termination.
6. **Full A → B → C → D → E:** Run authorized, unauthorized, cross-tenant, conflicting-version, timeout, and invalid-schema scenarios end to end.

---

## 7. Final Release-Readiness Criteria
- All **OD-01..OD-07** approved by project coordinator.
- All **6 P0** blockers resolved.
- All required **P1** items resolved.
- Every component's test suite passes independently **and** end-to-end tests pass after sequential merge to `main`.
- `git log` / `main` clean with no duplicate `component_a/` copies or unrelated histories.
