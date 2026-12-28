# Stage 8 advanced improvements

## Assessment

The existing packager already checked delivered support, source eligibility, material conflicts and incomplete analysis. Its decision explanation lacked independent dimensions, the original query, and individual rejection summaries. Known budget exhaustion could result in a qualified status instead of a blocking decision.

## Decision logic

Hard gates precede score thresholds. Missing mandatory support, material conflicts, invalid integrity, unmet source requirements and known incomplete mandatory analysis block sufficiency. Invalid temporal evidence cannot satisfy a mandatory requirement when valid evidence is unavailable. Historical evidence may remain visible alongside the valid version.

The existing three evidence statuses and separate processing-error contract remain. Missing reports and material validation rejections retain the existing conditional status when no other hard gate fails. They cannot produce unqualified sufficiency. This compatibility behavior differs from a stricter policy that would classify every incomplete analysis as insufficient.

## Scoring

Dimension indicators cover mandatory coverage, relevance, conflicts, provenance, temporal validity, integrity, analysis, context and dependencies. They are heuristic indicators, not probabilities. Existing coverage/relevance weighting remains the default. Optional dimension weights can be configured and are validated. Calibration callbacks are bounded and cannot override gates. No statistical calibration was validated.

## Packaging

Decision details now include the original query when provided, supported and missing mandatory IDs, gate outcomes, dimension scores, limitations, additional requirement IDs needing evidence, and up to 1,000 individual rejection summaries. Existing coverage, conflicts, citations, provenance, context traces and token usage remain in their original fields. Evidence passages are not added to the new summaries.

The Component E public package shape remains unchanged. The existing lossy adapter still requires explicit permission for conditional results. Live E integration and a team decision on strict incomplete-analysis semantics remain outstanding.

## Verification

| Check | Result |
| --- | --- |
| Baseline full suite | 324 passed, 6 warnings |
| Focused Stage 8 | 14 passed, 2 warnings |
| Final full suite | 332 passed, 6 warnings |
| Compilation | 53 files passed |
| Imports | 21 modules passed |
| Hash seeds 1, 42, 123 | 8 new tests passed per seed |

D-01 and D-02 regression tests pass in the complete suite. Tests cover gate precedence, optional and mandatory requirements, dependency and budget failures, deterministic dimensions, invalid weights and low scores. Existing tests cover provenance, temporal validity, citations, compression, error handling and the E adapter.

## Performance

Single traced packaging runs with 100 and 1,000 delivered synthetic records took 0.021 and 0.110 seconds and allocated peaks of 0.15 and 1.29 MiB. Context construction was excluded. These measurements do not establish production throughput. Existing comparison limits bound upstream matrices; supplied evidence and trace sizes still influence packaging cost.

## Limitations

Source trust, semantic support and calibration depend on external validation. Rejected records with unknown content cannot be classified by actual materiality. A strict change to the legacy conditional status needs a joint contract decision. Large outputs may require additional deployment-specific limits. No live C/E integration was run.

## Files changed

- `config.py`
- `pipeline.py`
- `stages/stage8_packaging.py`
- `tests/test_stage8_advanced.py` (new)
- `STAGE8_ADVANCED_IMPROVEMENTS_REPORT.md` (new)

Branch remains Component-D. Stage 6–8 changes are uncommitted. No push, merge or rebase was performed.
