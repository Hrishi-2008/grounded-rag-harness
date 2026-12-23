# Stage 6 — Query coverage

## A09 follow-up

The planner splits repeated explicit questions and marks unresolved
coordination for review. Such requirements cannot be fully covered until
decomposed. An optional local extractive QA adapter validates source spans
and uses a caller-selected threshold. It remains untested with a real model.
See [semantic evaluation](SEMANTIC_EVALUATION.md) for metrics and limitations.

## Earlier stage review

Decision — **Partially verified**. The requirement matrix and hard support
semantics are implemented. Real NLI support quality remains unverified.

| Technique and purpose | Implementation / correction | Configuration / dependency | Tests and evidence | Status |
|---|---|---|---|---|
| Decomposition — split requirements | Explicit question/semicolon boundaries | Query text | test_stage6_coverage.py | Verified for rules |
| Intent and entities — describe requested information | Rule-based intent and named-phrase extraction | QueryAspect | Intent fixture | Verified for rules |
| Mandatory and optional requirements | Explicit optional marker and weights | QueryAspect.mandatory / weight | Planning and weighted tests | Verified |
| Requirement mapping — link evidence | Added per-requirement, per-chunk matrix | max_coverage_pairs | Matrix and budget tests | Verified |
| NLI support validation | Added hypothesis-builder adapter; quote must occur in source | NLI provider and support_confidence_threshold | Fake NLI and invalid quote tests | Interface verified |
| Contradiction-aware coverage | Material conflicts mark support contested | Stage 5 report | Pipeline conflict test | Verified |
| Weighted coverage — summarize without hiding gaps | Retain individual results and weighted ratios | Requirement weights | Partial and weighted tests | Verified |
| Missing evidence — avoid unsupported claims | No verifier produces unknown results | SupportVerifier | Mention-only regression | Verified |

Files — `stages/stage6_coverage.py`, `stages/evidence_models.py`,
`pipeline.py`, `config.py`, `tests/test_stage6_coverage.py`.
Stage tests — 5 passed. Full suite after Stage 6 — 100 passed.
General query decomposition and hypothesis construction require task-specific
evaluation. Keyword overlap alone cannot establish support.
