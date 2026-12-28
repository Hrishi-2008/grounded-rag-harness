# Stage 6 advanced improvements

## Assessment

The original planner split explicit questions and flagged ambiguous coordination. The coverage matrix already required verifier-backed quotes. Its Cartesian ordering could exhaust the budget on early requirements, and optional missing requirements could prevent full sufficiency.

## Design

Requirements retain the original query and expose explicit time, numerical and conditional hints. Existing intent and entity fields remain available. Explicit dependencies can be supplied through the existing query requirements interface. Unknown dependencies and cycles are rejected.

The scheduler visits mandatory requirements in round-robin order before optional requirements, preserving incoming evidence order. It reports skipped counts per requirement. At most 128 requirements are accepted. The verifier remains responsible for actual support. A quote must occur in its source chunk. Explicit year and simple numerical bounds are checked conservatively against the quote.

The matrix distinguishes supported, partial, unknown, unsupported, contradicted, contested and dependency-unresolved results. Stage 5 material conflicts qualify evidence. Dependencies allow separately verified chunks to support linked requirements. Missing intermediate support blocks dependent requirements. Stage 8 receives these states and prevents unqualified sufficiency when mandatory analysis is incomplete.

## Algorithms deferred

General query rewriting, automatic multi-hop inference, arbitrary unit conversion and inferred entity links require validated domain models. Explicit dependency links do not establish the correctness of an inference chain by themselves. Constraints are surface checks and do not replace semantic verification. No real model was executed.

## Verification

| Check | Result |
| --- | --- |
| Baseline full suite | 309 passed, 6 warnings |
| Focused Stage 6 | 15 passed |
| Stage 1–5 and P0 filtered regression group | 183 passed |
| Final full suite | 318 passed, 6 warnings |
| Compilation | 51 files passed |
| Imports | 21 modules passed |
| Hash seeds 1, 42, 123 | 9 new tests passed per seed |

The existing synthetic evaluation with fixture verification reports requirement recall 0.75 and false sufficiency rate 0.0. This small hand-authored evaluation does not establish production accuracy.

## Resource observations

Single traced runs with 10 requirements, 100 or 1,000 evidence records and a 50-pair budget used approximately 0.07 MiB peak traced allocation and 0.001–0.002 seconds for coverage processing. The matrix contains at most the comparison budget. Real verifier latency is unmeasured. Existing pipeline caching and batching remain in use.

## Compatibility and limitations

Changes are additive to requirement and coverage records. Stage 7 consumes the existing coverage and conflict interfaces. Stage 8 checks mandatory delivery, dependency resolution and skipped mandatory comparisons. D-01 and D-02 remain covered by the full suite. Explicit requirements are recommended for complex comparisons and multi-hop questions. Live C/E integration and calibrated semantic models remain unverified.

## Files changed

- `pipeline.py`
- `stages/evidence_models.py`
- `stages/stage6_coverage.py`
- `stages/stage8_packaging.py`
- `tests/test_stage6_advanced.py` (new)
- `STAGE6_ADVANCED_IMPROVEMENTS_REPORT.md` (new)
