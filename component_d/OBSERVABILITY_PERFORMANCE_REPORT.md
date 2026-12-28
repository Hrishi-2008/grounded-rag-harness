# Observability and performance engineering

## Existing support and A13

The runtime already collected stage timings, provider calls, retries, cache and throttling counters. Packaging exposed execution metrics, token usage, coverage, conflict and selection summaries. Structured correlated events, a bounded trace and pipeline duration were missing. Deployment telemetry, real provider latency and load behavior remain unverified.

A13 is partially addressed for local diagnostics. Distributed telemetry, operational alerts and real workload evaluation remain open.

## Instrumentation

Set `enable_observability=True` in ComponentDConfig to enable tracing. The default is off. Pass `trace_sink` to assess for a custom event consumer, or use the standard `component_d.observability` logger and its structured `component_d_event` extra field. Configure `observability_log_level` and `trace_max_events` on the config.

Events include execution and pseudonymous request IDs, stage span IDs, dependencies, duration, status and provider counter events. The returned decision details contain bounded events, dropped-event and sink-failure counts, total duration and stage summaries. The existing execution metrics remain available. Trace sinks are synchronous and exceptions are caught. A slow sink can add latency.

Logs do not include query text, document text, provider exception messages or cache keys. The request ID is hashed for correlation and is pseudonymous, not anonymous. The evidence package itself still contains source material and the original query as required by its contract. Deployment retention and access policies need separate review.

## Verification

| Check | Result |
| --- | --- |
| Baseline | 340 passed, 6 warnings |
| Focused new tests | 4 passed |
| Final full suite | 344 passed, 6 warnings |
| Compilation | 58 files passed |
| Imports | 24 modules passed |
| Hash seeds 1, 42, 123 | 4 tests passed per seed |

Tests cover correlation, event limits, sink failure, absence of source text in events, error classification and disabled tracing. The full suite includes D-01 and D-02 regressions.

## Synthetic performance

Run `python -m component_d.benchmark_observability`. Each case uses 40 full pipeline runs with synthetic evidence and a fixture verifier. Tracemalloc was enabled. One local run produced:

| Candidates | Trace | Median seconds | P95 seconds | Runs/s | Peak MiB |
| --- | --- | ---: | ---: | ---: | ---: |
| 1 | off | 0.003044 | 0.003286 | 315.86 | 0.090 |
| 1 | on | 0.003215 | 0.003656 | 303.29 | 0.103 |
| 20 | off | 0.060325 | 0.062872 | 16.85 | 1.689 |
| 20 | on | 0.061373 | 0.064132 | 16.58 | 1.730 |

These are local nearest-rank sample percentiles. Forty samples provide a descriptive comparison only. Real model, concurrent load and production P95 remain unmeasured. Existing benchmark_optimizations.py covers synthetic cache and parallel provider behavior.

## Operational limits

Provider slot waits and retries are bounded, but running callbacks cannot be forcibly cancelled. End-to-end deadlines and cancellation require provider cooperation and realistic integration testing. Trace event storage is capped per assessment. Provider model identifiers, external telemetry export, queue-depth and process-memory monitoring are not implemented. No real provider or C/E integration was run.

## Files changed

- `config.py`
- `optimization/runtime.py`
- `pipeline.py`
- `observability.py` (new)
- `benchmark_observability.py` (new)
- `tests/test_observability.py` (new)
- `OBSERVABILITY_PERFORMANCE_REPORT.md` (new)

Branch remains Component-D. All changes remain uncommitted. No push, merge or rebase was performed.
