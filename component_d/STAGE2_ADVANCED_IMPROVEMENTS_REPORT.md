# Stage 2 advanced reranking improvements

## Initial assessment

The baseline suite passed 241 tests. Stage 2 already supported lexical, glossary,
cross-encoder and injected LLM scorers, weighted upstream fusion, batching,
runtime retries and opt-in lexical fallback. It scored every candidate and
retained only the highest relevance scores before Stage 5 analysis.

The principal gaps were lost alternative evidence under the pool cap, repeated
scoring of identical passages, implicit ranks for missing signals and no
candidate-level scoring limit. Actual model quality was unverified.

## Algorithms and decisions

| Approach | Decision |
|---|---|
| Cross-encoder | Retained explicit local loading and sigmoid scoring; configurable inference batch size and maximum token length. Model cache remains bounded to two instances. |
| Bi-encoder | Added opt-in injected embedding provider with cosine scoring and bounded per-instance LRU embedding cache. No model is downloaded. |
| RRF | Added opt-in weighted reciprocal-rank fusion of raw vector and keyword channels. Fused rank is a fallback when neither enabled raw channel is available, avoiding double counting it. |
| Normalization | Retained weighted mode as default. Cosine maps to [0, 1]; keyword scores use scale-safe per-pool min-max normalization. Missing rank no longer invents an input-order rank. |
| ColBERT / MonoT5 | Deferred. Indexing, generation or model runtime costs require independent quality and latency evidence. |

## Ranking architecture

1. Validate the candidate count and query length before scoring.
2. Score unique passage texts in bounded batches, then map scores back to every
   distinct source reference. Runtime caching, retry and fallback remain active.
3. Fuse scores with upstream signals using weighted mode or opt-in RRF.
4. Sort deterministically by relevance and document/version/chunk identity.
5. Retain the highest scores plus up to three reserved slots, limited to one
   quarter of the pool. Prefer linked parents, alternate versions, distinct
   sources and query cues. These are retention hints and do not boost scores.
6. Stage 3 may adapt its selection pool. Stage 5 receives the full retained pool.
   Existing P0 truncation and validation gates remain authoritative.

Query cues recognize simple numeric, temporal, comparison, definition, technical
and multi-hop phrases. They do not establish semantic relevance or answerability.
Reserve can be disabled with `rerank_evidence_reserve=0`.

## Score semantics and limits

Weighted mode combines available normalized channels. Rank contributes `1/rank`,
or zero when missing. Keyword scores are normalized within the current pool;
equal scores map to 0.5. RRF ranks descending raw values with shared ranks for
ties, uses `(k+1)/(k+rank)` and averages weighted active channels. Missing values
in an active channel contribute zero. Enable vector and keyword weights explicitly.
Neither score is a calibrated probability. Raw vector scores in weighted mode
must be cosine values in [-1, 1]. RRF only assumes larger is better.

The candidate limit defaults to 10,000 and fails explicitly on overflow.
Cross-encoder token length defaults to 512. Bi-encoder batches, dimensions and
cache entries are bounded by its constructor. Provider I/O timeouts and encoder
token limits remain the caller's responsibility. Runtime retries only transient
failures. Invalid scores fail rather than silently falling back.

## Files modified

- `config.py`
- `stages/stage2_reranking.py`
- `evaluate_semantics.py`
- `evaluate_reranking.py` (new)
- `tests/test_stage2_advanced.py` (new)
- `STAGE2_ADVANCED_IMPROVEMENTS_REPORT.md` (new)

## Evaluation

The hand-authored `a09-synthetic-v1` ranking fixture produced the following
results. These compare the lexical and glossary scorers, not trained models.

| Metric | Lexical | Glossary |
|---|---:|---:|
| MRR | 0.500 | 0.625 |
| NDCG@3 | 0.693 | 0.750 |
| Precision@3 | 0.667 | 0.667 |
| Recall@3 | 1.000 | 1.000 |

The synthetic 1,000-candidate benchmark ran five iterations in 0.345 seconds
(approximately 14,505 candidates/s) on the local runtime. It excludes validation
and real model inference. Reversing candidate order produced the same retained
ranking for the benchmark. The cross-document regression demonstrates a conflict
retained by the reserve policy. This does not establish corpus-wide recall gains.

Run `python -m component_d.evaluate_reranking` to repeat the synthetic evaluation.

## Verification

- Baseline full suite **241 passed**, six warnings.
- Focused Stage 2 suite **26 passed**.
- Stage 1 and P0 regression suite **81 passed**.
- Final full suite **258 passed**, six legacy E-adapter warnings.
- **47** Python files compiled in memory and **21** modules imported.

Tests ran in a staged copy. Cross-encoder and bi-encoder tests used synthetic
providers. No real model inference or independent domain evaluation was run.

## Compatibility and limitations

Stage 1 chunk fields and Stage 3–8 contracts are unchanged. Stage 4 authority
still relies on its registry; Stage 2 does not trust declared authority to boost
scores. Stage 5 cannot examine candidates outside the retained cap, and P0 marks
that analysis incomplete. Parent and version retention are best effort within
the reserve. Minority views without identifiable cues can still be missed.

The reserve policy and score fusion need independent domain labels and latency
measurements before production tuning. Real model API compatibility, device
contention, tokenization and timeouts remain to be verified with approved models.
