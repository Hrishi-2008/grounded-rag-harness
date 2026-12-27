# Component A — Pre-Merge Implementation Spec (Updated)

> **Branch inspected:** `origin/Component-A` (`ccba63f`, **v1.1.0**, merge-base `4fc20b9`)  
> **Directory:** `component_a/`  
> **Status:** Phase 5 OCR + v1.1 integration handoff (`Representation`, `Delivery`, `IntakeNotice`, `Receipt`).

---

## 1. Component Overview & New in v1.1
Component A ingests PDF, DOCX, TXT, CSV, and HTML files, verifies signed access context, scans with YARA-X, parses (now with OCR via `app/parsers/ocr.py`), redacts PII/secrets, tracks versions in SQLite, and releases `NormalizedDocument` (v1.0) wrapped in v1.1 companion handoff records (`app/schemas/companion.py`, `app/handoff.py`, `app/processing/release.py`).

## 2. Key Contracts Produced
- `component_a/app/schemas/output.py`: `NormalizedDocument` (`schema_version="1.0"`, unchanged so readers don't break).
- `component_a/app/schemas/companion.py`:
  - `component-a.representation/1` (`representation_id`, `generation`, `content_hash`, `protected_digest`, `access_digest`, `policy_version`, `lineage_ref`)
  - `component-a.delivery/1` (`Delivery` binding `Representation` + `NormalizedDocument`)
  - `component-a.notice/1` (`IntakeNotice` for non-indexed jobs)
  - `component-a.receipt/1` (`Receipt` from Component B)
- Exported schemas/fixtures: `component_a/contracts/schema/*.schema.json`, `component_a/contracts/handoff/*.json`, `component_a/contracts/pipeline/*.json` (now includes `scanned_pdf.json`).

## 3. Integration Problems Affecting Component A
- **P0-01 (Principal format):** A's sample `access_context.allowed_groups` uses bare strings (`"all-employees"`); B strictly requires canonical prefixed principals (`^(group|user|role):\S(.*\S)?$`).
- **P0-03 (Duplicate copy on B's branch):** `origin/b/integration-fixes` carries an outdated `component_a/` v1.0 (`8de33b3`). A's `origin/Component-A` (`ccba63f`) must be the authoritative copy merged to `main` first.
- **P0-04 (`Delivery` handoff):** Coordinate with B so B reads `Representation.representation_id` and emits `Receipt` (`component-a.receipt/1`).
- **P1-03 (Python version):** `component_a/pyproject.toml` pins `requires-python = ">=3.11,<3.12"`, excluding the repo `.venv` (`3.12.10`).
- **P1-05 (`tenant_id` casing):** Sample uses `"TENANT_ACME"` vs `"acme"` in C/E.

## 4. Required Implementation Changes

| Change ID | Priority | File | Required Behaviour |
| :--- | :--- | :--- | :--- |
| **A-01** | P0 | `component_a/app/schemas/output.py` / `companion.py` | Once **OD-01** is approved, document & enforce canonical principal format (`group:*`, `user:*`, `role:*`) in `access_context`. |
| **A-02** | P1 | `component_a/pyproject.toml` | Resolve **OD-04** (standardize on Python 3.11 or test & relax to `>=3.11,<3.13`). |
| **A-03** | P1 | `component_a/app/schemas/examples.py` & `scripts/` | Align `tenant_id` format per **OD-02** and regenerate `component_a/contracts/`. |
| **A-04** | P0 | Git coordination | Merge `origin/Component-A` v1.1 to `main` **before** B merges (so B drops its stale v1.0 `component_a/` copy). |

## 5. Verification
From `component_a/` (in A's Python 3.11 + OCR/NLP env):
```powershell
python -m pytest -q
python -m scripts.export_contracts
```

## 6. Explicit Restrictions
Do **not** modify `component_b/`, `c_retrieval/`, `component_d/`, or `component_e/`.
