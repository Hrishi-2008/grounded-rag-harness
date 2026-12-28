# Optimization review

| Technique | Purpose and implementation | Configuration / limits | Test evidence | Status |
|---|---|---|---|---|
| Caching | Reuse provider batches and token counts within one assessment | enable_cache, cache_ttl_seconds, cache_max_entries | test_optimization.py TTL and eviction | Verified locally |
| Retry | Retry idempotent provider calls on transient errors | max_retries, retry_backoff_seconds | Transient and permanent failure tests | Verified |
| Fallback | Opt-in lexical reranking and extractive compression fallback | allow_lexical_rerank_fallback | Stage 2 and 7 failure tests | Verified locally |
| Rate limiting | Bound request spacing and concurrent provider calls | max_requests_per_second, provider_rate_limits, ExecutionLimits | Rate and concurrency tests | Verified locally |
| Monitoring | Record stage latency, calls, retries, hits, errors and throttles | decision_details.execution_metrics | Pipeline metrics test | Verified |
| Batching | Send ordered reranker, NLI and support batches | rerank_batch_size | Stage 2, 5 and 6 fake-provider tests | Verified with fakes |
| Bounded parallelism | Run independent authority and conflict assessment concurrently | enable_parallel_processing, max_parallel_workers | Ordered bounded execution test | Verified |
| Thresholding | Apply relevance, confidence and hard decision gates | ComponentDConfig | Stage 3, 6 and 8 boundary tests | Verified locally |
| Deduplication | Preserve distinct references while removing confirmed repetitions | Stage 1, 3 and 7 | Duplicate and overlap tests | Verified locally |

The runtime cache is assessment-local. To coordinate provider limits across
simultaneous assessments, pass the same `ExecutionLimits` instance to each
call. Provider stage names include `reranker`, `nli` and `support`.
Provider operations must be idempotent and enforce their own I/O timeouts.
Real service throughput and model latency have not been measured.

Tests — 5 optimization tests passed, plus stage-specific fallback and batching
tests. Full local suite after integration — 119 passed.
