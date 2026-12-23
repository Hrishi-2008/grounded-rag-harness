# Stage 7 — Context engineering

## A11 budget validation

The optional prompt renderer counts the full downstream template. Without it,
the existing reservation-based path remains available. Token counting modes
are recorded. Known conflicts that cannot fit are explicitly reported, and
coverage is rechecked after packing. Actual tokenizer integration is pending.
See [A11 validation](CALIBRATION_POLICY_VALIDATION.md).

## Earlier stage review

Decision — **Functionally verified with local fixtures**. The default tokenizer
is approximate. Model-specific tokenization and compression need project data.

| Technique and purpose | Implementation / correction | Configuration / dependency | Tests and evidence | Status |
|---|---|---|---|---|
| Token counting — measure context | Approximate counter and tokenizer adapter | token_counter | Invalid counter and budget tests | Verified locally |
| Budgeting — reserve room | Count query, instructions and generation; validate final context | max_context_tokens, reserves | Query reserve test | Verified |
| Ordering — retain useful evidence | Prioritize conflicts, supported requirements, authority and relevance | Coverage and conflict reports | Pipeline tests | Implemented |
| Deduplication — remove repeated references | Deduplicate exact references | Stable chunk identity | Existing selection tests | Implemented |
| Chunk merging — remove repeated boundary text | Merge exact adjacent overlap within one source location | min_chunk_overlap_tokens | Overlap and citation test | Verified |
| Extractive compression — retain relevant original sentences | Sentence-aware selection with source spans | Query and coverage | Relevant sentence test | Verified |
| Abstractive compression — optional rewrite | Require caller validation; fall back to extractive on failure | Compressor and compression_validator | Rejection test | Interface verified |
| Citation preservation | Keep a citation per packed item | CitationRef | Overlap and pipeline tests | Verified |
| Truncation handling | Report fragments and compressed items | Context warnings | Budget tests | Verified |

Files — `stages/stage7_context.py`, `stages/evidence_models.py`,
`pipeline.py`, `tests/test_stage7_context.py`, `config.py`.
Stage tests — 5 passed. Full suite after Stage 7 — 105 passed.
Actual model tokenizer and compression quality were not verified.
