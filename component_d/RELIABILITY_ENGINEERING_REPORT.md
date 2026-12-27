# Reliability engineering review

## Findings and changes

The existing runtime bounded worker count, retries, cache size, provider-slot waits, comparison budgets and trace storage. It lacked a shared assessment deadline and cancellation signal. Synchronous providers could continue running after a caller stopped waiting.

The optional `ExecutionControl` supplies an assessment deadline, per-stage timeouts and a cancellation signal. Pass it to `assess(..., execution_control=control)`. Its deadline begins at construction. Runtime checkpoints cover stages, provider returns, retry delays, capacity waits and concurrent waits. Cancellation and deadline failures return processing errors with no evidence status. Late results are not cached or published. Parallel waits cancel pending futures and stop waiting for running callbacks when control expires.

Stage and pipeline timing now use a high-resolution monotonic performance counter. This avoids zero-duration measurements for short operations on the tested Windows host.

## Cancellation and deadline limitations

These controls are cooperative. A synchronous callback that ignores cancellation can continue until it returns. A direct synchronous call cannot be interrupted by this runtime. A worker abandoned during a parallel wait may continue running. Providers must enforce their own I/O deadlines and use the control signal where practical. Stage timeouts are checked at boundaries and cooperative waits. Long CPU loops are not preempted. No hard process-level deadline is provided.

## Concurrency and resources

Worker-window submission, per-assessment cache capacity and shared optional provider limits remain in use. Concurrent identical calls can coalesce. Results retain input order. The full suite covers version-aware deduplication, mandatory coverage, D-01 parent analysis and D-02 rejected evidence. Trace storage and token budgets remain configurable. Memory use depends on input sizes and provider allocations. There is no global process memory cap or unbounded-provider termination mechanism.

## Verification

| Check | Result |
| --- | --- |
| Baseline full suite | 344 passed, 6 warnings |
| Focused reliability, P0, optimization and observability | 32 passed |
| Final full suite | 355 passed, 6 warnings |
| Compilation | 61 files passed |
| Imports | 26 modules passed |
| Hash seeds 1, 42, 123 | 11 reliability tests passed per seed |

Tests exercise cooperative wait interruption, retry cancellation, late results, parallel cancellation with an uncooperative callback, invalid timeouts and 20 concurrent assessments.

## Synthetic benchmarks

Run `python -m component_d.benchmark_reliability`. One local run with 30 samples per case:

| Candidates | Workers | Median seconds | P95 seconds | Runs/s | Single-run peak MiB |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 1 | 0.000772 | 0.000963 | 1157.87 | 0.043 |
| 20 | 1 | 0.010633 | 0.012094 | 91.99 | 1.113 |
| 100 | 1 | 0.014094 | 0.015516 | 69.80 | 1.302 |
| 20 | 4 | 0.032322 | 0.076391 | 93.14 | 1.110 |

For 20 candidates, median conflict analysis was 0.006867 seconds and context construction 0.000456 seconds. The benchmark reports all measured stage medians. The P95 values describe these small samples only. Concurrent CPU work did not materially improve throughput in this run.

The existing synthetic provider benchmark recorded 24 calls without caching and 4 with repeated keys and caching. Its parallel repeated case took 0.0352 seconds without caching and 0.0075 seconds with caching. Real provider latency, cancellation and production throughput remain unverified.

## Files changed

- `optimization/control.py` (new)
- `optimization/__init__.py`
- `optimization/runtime.py`
- `pipeline.py`
- `observability.py`
- `tests/test_reliability.py` (new)
- `benchmark_reliability.py` (new)
- `RELIABILITY_ENGINEERING_REPORT.md` (new)

Branch Component-D. Existing uncommitted work was preserved. No commit, push, merge or rebase was performed.
