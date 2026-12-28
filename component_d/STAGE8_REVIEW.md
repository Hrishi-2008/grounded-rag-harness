# Stage 8 — Sufficiency and packaging

## A11 calibration validation

Decision details expose score components, thresholds and calibrator identity.
The packaging gate checks rendered citation support and retains conflict and
incomplete-analysis safeguards. The offline monotonic fit is experimental.
The synthetic holdout did not improve accuracy. See
[A11 validation](CALIBRATION_POLICY_VALIDATION.md).

## Earlier stage review

Decision — **Functionally verified with fixtures**. Production calibration and
the final Component E contract require team agreement.

| Technique and purpose | Implementation / correction | Configuration / dependency | Tests and evidence | Status |
|---|---|---|---|---|
| Weighted scoring — summarize evidence | Configurable coverage and relevance weights | coverage_score_weight, relevance_score_weight | Decision tests | Verified |
| Mandatory hard gates | Missing mandatory support always prevents sufficient | Coverage matrix | Five-aspect regression | Verified |
| Conflict assessment | Material conflicts force insufficient; qualified conflicts prevent sufficient | Stage 5 report | Pipeline conflict tests | Verified |
| Provenance assessment | Require registered supporting sources by default | SourceRegistry, source policy | Unknown-source test | Verified |
| Conditional decisions | Preserve partial and qualified outcomes | Decision thresholds | Pipeline tests | Implemented |
| Calibration | Optional validated calibration callback | Project evaluation data | Invalid calibrator test | Interface verified |
| Schema and budget validation | Pydantic package and citation/budget checks | EvidencePackage | Pipeline tests | Verified |
| Packaging — retain evidence findings | Include matrix, conflicts, provenance, reasons, warnings and usage | EvidencePackage | Pipeline tests | Verified |
| Error propagation | Upstream error status remains processing error | C status | Error-status test | Verified |
| E adapter compatibility | Return E's four fields; require explicit acceptance of lossy mappings | allow_lossy | Representative Assessment fixture | Verified with fixture |

Files — `stages/stage8_packaging.py`, `contracts.py`, `adapters.py`,
`pipeline.py`, `tests/test_stage8_packaging.py`, `tests/test_contracts.py`.
Stage tests — 6 passed. Full suite after Stage 8 — 111 passed.
The E adapter requires callers to retain the full package when accepting a
lossy mapping. Calibration has not been fitted to evaluation data.
