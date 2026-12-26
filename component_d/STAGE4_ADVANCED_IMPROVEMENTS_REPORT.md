# Stage 4 advanced improvements

## Initial assessment

The baseline suite passed 270 tests. Stage 4 already used a version-keyed registry and explicit authority ranking, but lacked detailed provenance validation, reference-based content checks and explicit historical/current evaluation. Registered status alone could obscure invalid declarations. Stage 3 and Stage 4 also needed consistent category resolution.

## Provenance and identity

Source records can now retain source references, category, origin, modification and retrieval times, supersession information and fingerprints. Existing chunk provenance remains available downstream. Document and version keys remain distinct, as do chunk and parent identities. Declared identity and timestamps are checked against the available evidence and registry. Missing, declared, registered and invalid states are distinguished. Invalid declarations and content mismatches prevent unqualified sufficiency. Registration alone does not authenticate a source.

## Authority and time

The caller supplies the authority policy, optional domain and category-to-level mappings. No universal ranking is inferred. Stage 3 retention and Stage 4 evaluation use the same level resolution. Relevance remains a separate score. Unknown levels remain unknown.

Temporal evaluation uses an explicit reference date and mode. Current and historical requests require known effective dates for unqualified sufficiency. Expiration and dated supersession are evaluated against the reference date. Historical requests do not apply the current-age limit. Missing or malformed timestamps are surfaced. Historical records published or modified later are flagged for review. No wall clock is consulted.

## Integrity design and algorithms

Version-keyed registry lookup and Stage 1's existing domain-separated SHA-256 content fingerprint are reused. A chunk hash is matched against a supplied registry reference when available. A declaration without a reference remains unverified. Optional `require_content_match` makes matching mandatory for sufficiency. Document fingerprints are preserved as metadata and are not independently verified. Canonical metadata hashing, signed manifests and external trust infrastructure were deferred because no approved manifest or trust authority is available.

## Downstream compatibility

Stage 5 uses supersession dates to distinguish nonoverlapping periods. Stages 7 and 8 distinguish material conflicts from nonmaterial historical differences. Stage 8 carries provenance details and checks integrity and requested temporal validity. Coverage continues to use the existing evidence identities. Existing public output fields are retained and provenance details are additive. No Component C or E files were changed.

## Verification

| Check | Result |
| --- | --- |
| Baseline complete suite | 270 passed |
| Focused Stage 4 | 17 passed |
| Stage 1–3 and P0 regression group | 123 passed |
| Final complete suite | 287 passed, 6 warnings |
| Compilation | 49 Python files passed |
| Imports | 21 modules passed |
| Hash seed checks | Stage 4 tests passed with seeds 1, 42 and 123 |

Tests exercise policy resolution, identity and parent mismatch, malformed dates, historical and current validity, supersession, fingerprint matching, unknown sources and downstream sufficiency. Tests use synthetic, explicitly supplied records and policies.

## Performance observations

Single synthetic traced runs with 1,000 and 5,000 records took approximately 0.034 and 0.176 seconds for lookup without hashing, and 0.043 and 0.212 seconds with hashing. Peak traced memory was approximately 1.86–9.63 MiB across these runs. These measurements are illustrative and do not establish production throughput. Registry lookup is keyed by document and version; hashing scales with text length. No new persistent cache is introduced.

## Files changed

- `config.py`, `pipeline.py`
- `stages/evidence_models.py`, `stages/stage1_validation.py`, `stages/stage3_selection.py`
- `stages/stage4_authority.py`, `stages/stage5_conflicts.py`, `stages/stage7_context.py`, `stages/stage8_packaging.py`
- `tests/test_stage4_advanced.py` (new)
- `STAGE4_ADVANCED_IMPROVEMENTS_REPORT.md` (new)

## Remaining limitations

Registry trust and domain policy approval remain the caller's responsibility. A matching hash proves equality to the supplied reference, and authenticity depends on how that reference was obtained. Real source integration, authoritative policy approval and document-level verification require external inputs. Historical publication or modification warnings require interpretation by the consuming application. No live Component C/E integration was exercised.
