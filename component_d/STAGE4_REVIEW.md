# Stage 4 — Provenance and authority

## A11 policy validation

The optional AuthorityPolicy supplies explicit precedence and age rules.
Registered version-specific records determine authority. Declaration conflicts
and missing dates are surfaced. The legacy hierarchy remains provisional.
Policy references are caller-supplied and do not establish approval.
See [A11 validation](CALIBRATION_POLICY_VALIDATION.md).

## Earlier stage review

Decision — **Partially verified**. Source registry and date assessment are
implemented using caller-supplied records. No live registry was available.

| Technique and purpose | Implementation and correction | Configuration / dependency | Tests and evidence | Status |
|---|---|---|---|---|
| Metadata validation — identify declared fields | Retain declarations separately from assessed authority | Candidate metadata and provenance | Unregistered declaration test | Verified |
| Source registry — identify recognized versions | Added explicit version-specific SourceRecord lookup | Caller-supplied SourceRegistry | Version and mismatch tests | Verified with fixtures |
| Version tracking — avoid cross-version substitution | Registry key includes document and version | Document IDs and versions | Version-specific test | Verified |
| Authority hierarchy — order by agreed precedence | Only registered levels influence priority | authority_ranking | Authority and pipeline tests | Verified |
| Recency — evaluate effective dates | Added explicit as_of date, expiry and future states | SourceRecord, as_of | Date boundary tests | Verified |
| Provenance traceability — retain assessment findings | Registry status, declared level and recency carried in intermediate records | AuthorityEvidence | Registry tests | Implemented |
| Hash/signature verification | Outside the security-focused scope of this work | Separate qualified review | Not executed | Not assessed |

Files — `stages/stage4_authority.py`, `stages/evidence_models.py`,
`pipeline.py`, `tests/test_stage4_authority.py`.
Stage tests — 6 passed. Full suite after Stage 4 — 90 passed.
Unknown registry entries remain unknown. Publication date does not override
authority. Registry policies and effective-date conventions need team agreement.
