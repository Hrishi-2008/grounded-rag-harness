# Stage 5 advanced improvements

## Assessment

The existing stage already retained versioned claims, bounded pair scheduling, optional local NLI and D-01 parent evidence integration. Its numeric rules could confuse identifiers or dates with measurements, and NLI output validation did not establish that scores formed a probability distribution. Provider failures had no qualified fallback.

## Implementation

Claims retain original text and offsets alongside conservative subject, predicate, object, polarity, condition, quantity and time hints. These fields describe surface parsing and are not verified facts. Existing entity resolvers remain available. Exact polarity groups receive scheduling priority alongside numeric and cross-document groups. The existing comparison limit and deterministic ordering remain in force.

Numeric comparison recognizes explicit units and converts seconds, minutes and hours within that dimension. Business, working, sick and calendar days remain distinct. Approximate bounds, unknown units and identifiers are not treated as exact numerical contradictions. Simple explicit disjoint years and registry validity periods can make a difference informational. Conditional scope mismatches abstain when a contradiction is suggested.

NLI responses are bounded and checked for count, type, finite scores and probability sum. The default failure mode remains an error. Optional incomplete mode uses literal fallback and records unresolved comparisons, preventing unqualified sufficiency. Low-confidence NLI also abstains. NLI remains an estimate and does not establish truth.

Conflict records retain source identities and claims and add explainable classification and material or informational severity. No automatic critical severity is assigned. Stage 6 mandatory coverage gaps are reported separately from contradictions. Stage 8 exposes comparison methods, skipped and unresolved counts and warnings, and gates incomplete analysis.

## Deferred algorithms

General semantic parsing, automatic entity linking, general unit conversion, calibrated severity and model calibration need independently reviewed domain data. No model was downloaded or executed. Unmatched-subject NLI remains explicitly opt-in. Rule-only neutral results can mean inconclusive evidence.

## Verification

| Check | Result |
| --- | --- |
| Baseline full suite | 287 passed, 6 warnings |
| Focused Stage 5 and ordering | 37 passed |
| Stage 1–4 and P0 regression group | 140 passed |
| Final complete suite | 309 passed, 6 warnings |
| Compilation | 50 files passed |
| Imports | 21 modules passed |
| Determinism | Focused tests passed with hash seeds 1, 42, 123 |

The existing synthetic A09 evaluation reports literal contradiction precision 1.0, recall 0.667 and F1 0.8 on six positive cases. This is a small hand-authored fixture, without independent label review. Real NLI results were not executed. New tests cover units, scope, temporal differences, invalid and failing providers, bounded batches, provenance and sufficiency gates.

## Resource observations

Synthetic traced runs with 100 and 1,000 single-claim records and a 50-comparison budget took approximately 0.017 and 0.089 seconds, with peak traced memory of 0.38 and 3.21 MiB. These are single local runs. Pair counts are quadratic in claim count but comparisons are capped. Provider batches use the existing batch size. Real provider latency and model memory remain unmeasured. No new cache or parallel workers were added.

## Compatibility and limitations

D-01 version-aware parent pooling and D-02 validation gates remain in place. Stages 6–8 retain their public contracts with additive diagnostics. Existing source text and conflicting evidence remain available. Real Component C/E integration and domain-specific semantic quality remain unverified. Rule extraction is limited to supported English patterns and cannot guarantee paraphrase recall or contradiction completeness.

## Files changed

- `config.py`
- `pipeline.py`
- `stages/evidence_models.py`
- `stages/stage5_conflicts.py`
- `stages/stage8_packaging.py`
- `tests/test_stage5_advanced.py` (new)
- `STAGE5_ADVANCED_IMPROVEMENTS_REPORT.md` (new)
