# Optimization layer audit

## Scope and baseline

Component D on Component-D. Baseline 332 tests passed with 6 warnings. The audit covers runtime execution and the eight-stage data flow. Measurements below use synthetic providers only.

## Inventory

| Mechanism | Status | Implementation and purpose | Limitations |
| --- | --- | --- | --- |
| Caching | Partial | optimization/runtime.py provides per-assessment TTL/LRU caching. Pipeline wrappers key token counts, support, NLI, parent resolution and compression by their inputs and provider identity. Stage 2 also has model and embedding caches. | Caller-supplied provider state must remain stable during an assessment. No distributed invalidation. Embedding cache lifetime differs from runtime lifetime. |
| Retry | Partial | Runtime retries transient errors, timeouts and connection errors with capped exponential backoff and jitter. | No interruption of a running provider or end-to-end deadline. Providers must implement I/O timeouts and idempotency. |
| Fallback | Partial | Stage 2 supports explicitly enabled lexical fallback and reports it. Stage 5 can mark NLI failure incomplete. Stage 7 requires validation for enabled abstraction. | Lexical and semantic results have different meanings. Provider quality remains unverified. |
| Rate limiting | Partial | ExecutionLimits shares concurrency slots and global/per-stage pacing across assessments when explicitly shared. | No token-per-minute quota or fairness guarantee. Waiting now has a configured limit. |
| Monitoring | Implemented | Runtime records stage duration, calls, cache hits, retries, throttles and errors. Pipeline packages metrics. | Timings are local aggregate observations. No external telemetry backend. |
| Batching | Implemented | Stage 2 batches unique passages; Stages 5 and 6 batch provider comparisons. Stage 7 counts tokens through a cached wrapper. | Provider batch efficiency depends on the model. Tokenization and metadata work are not generally batched. |
| Bounded parallelism | Partial | Runtime uses worker and provider-slot limits, preserves result order and runs independent authority/conflict work concurrently. | Running Python callbacks cannot be forcibly cancelled. Provider thread safety is the caller's responsibility. |
| Thresholding | Implemented | Config controls reranking, selection, NLI, support and sufficiency thresholds. Adaptive pools retain diversity cues. | Threshold calibration is domain dependent; truncation must remain visible. |
| Deduplication | Implemented | Stage 1 uses version-aware identity and exact fingerprints; Stage 2 shares scoring for identical text while retaining records. Stage 7 limits boundary overlap. | Similarity flags are heuristic. Text equality does not establish source identity. |

## Changes

Concurrent identical runtime cache misses now share one in-flight result, with bounded in-flight entries and exception propagation. Recursive same-key calls fail rather than wait on themselves. Provider attempts have a separate metric from logical calls. Capacity waits have a configurable timeout and reject excessive rate delays before reserving a slot. Parallel submission uses worker-sized windows while retaining input order.

Existing stage thresholds, evidence identity and fallback policies were retained. Runtime caches remain per assessment. Cache coalescing requires callers to use the same key only for equivalent operations.

## Synthetic measurements

Run `python -m component_d.benchmark_optimizations`. Each case makes 24 calls with a simulated 5 ms provider. Single local runs with tracing enabled:

| Case | Seconds | Provider calls | Peak MiB |
| --- | ---: | ---: | ---: |
| Unique, serial, no cache | 0.1345 | 24 | 0.002 |
| Unique, serial, cache | 0.1373 | 24 | 0.006 |
| Unique, parallel, no cache | 0.0401 | 24 | 0.061 |
| Unique, parallel, cache | 0.0369 | 24 | 0.062 |
| Repeated, serial, no cache | 0.1360 | 24 | 0.002 |
| Repeated, serial, cache | 0.0229 | 4 | 0.003 |
| Repeated, parallel, no cache | 0.0342 | 24 | 0.055 |
| Repeated, parallel, cache | 0.0073 | 4 | 0.061 |

The parallel repeated case recorded 16 cache hits and 4 coalesced waits. Timings depend on scheduling and are not production estimates. Real model throughput, batch-size trade-offs, provider throttling and latency remain unmeasured.

## Verification

Baseline 332 passed, 6 warnings. Final suite 340 passed, 6 warnings. Eight new tests passed with hash seeds 1, 42 and 123. Compilation passed for 55 files and imports for 22 modules. Tests cover concurrent misses, version-key changes, failed calls, recursive calls and bounded rate waits. The full suite includes D-01 and D-02 regressions.

## Remaining limitations and recommendations

Add provider-specific I/O deadlines and validate cancellation behavior with actual providers. Measure batch sizes and concurrency against representative workloads before changing defaults. Shared limits are opt-in. A full assessment deadline, distributed rate limits, fairness and token quotas remain unimplemented. Synthetic benchmarks do not establish production readiness. No live C/E integration was exercised.

## Files changed

- `config.py`
- `optimization/runtime.py`
- `tests/test_optimization_audit.py` (new)
- `benchmark_optimizations.py` (new)
- `OPTIMIZATION_LAYER_AUDIT_REPORT.md` (new)

Branch remains Component-D. Existing Stage 6–8 changes are preserved. No commit, push, merge or rebase was performed.
