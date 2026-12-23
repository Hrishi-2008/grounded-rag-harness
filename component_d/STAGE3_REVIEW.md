# Stage 3 — Evidence selection

Decision — **Functionally verified** for local selection algorithms. Parent
resolution uses caller-provided data and has not been tested against a live source.

| Technique and purpose | Implementation and correction | Configuration / dependency | Tests and evidence | Status |
|---|---|---|---|---|
| Threshold filtering — remove low relevance | Existing filter retained | min_relevance_threshold | test_stage3_selection.py | Verified |
| Coverage-aware selection — favor uncovered requirements | Added incremental lexical preference, used for selection only | selection_coverage_weight; Stage 6 Phase A | Coverage preference test | Verified |
| MMR — balance relevance and overlap | Existing MMR extended with source preference | mmr_lambda, selection_source_diversity_weight | Selection tests | Verified |
| Source diversity — favor distinct documents | Soft bonus, no one-source restriction | Source document IDs | Coverage and diversity test | Verified |
| Confirmed deduplication — remove repeated references | Identical references deduplicated; conflicting records rejected | Stable document/version/chunk IDs | Duplicate identity test | Verified |
| Parent expansion — restore context | Independently validate and score parents; reselect under Top-K | Optional resolver and ranker | Parent scoring, mismatch and limit tests | Verified with fakes |
| Selection traceability — explain selection | Added selection reason on returned records | RankedEvidence | Selection tests | Implemented |

Files — `stages/stage3_selection.py`, `stages/evidence_models.py`,
`pipeline.py`, `config.py`, `tests/test_stage3_selection.py`.
Stage tests — 4 passed. Full suite after Stage 3 — 84 passed.
The lexical preference guides ordering and does not establish answer support.
