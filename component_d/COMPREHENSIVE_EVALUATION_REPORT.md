# Comprehensive evaluation

## Scope and provenance

The new evaluator uses 16 hand-authored synthetic cases in `evaluation_cases.py`. Labels are illustrative and have not been independently reviewed. The source registry and support verifier are fixture data. No public benchmark, live retrieval, real model inference or production traffic was evaluated.

Existing tools remain available. `evaluate_semantics.py` evaluates a separate synthetic ranking, relation and coverage fixture. `evaluate_reranking.py` measures synthetic reranking stability and throughput. `evaluate_calibration.py` evaluates a synthetic or supplied split. The optimization, observability and reliability benchmarks cover local execution behavior.

## Reproduction

Run from the repository root.

```text
python -m component_d.evaluate_comprehensive --output component_d/COMPREHENSIVE_EVALUATION_RESULTS.json
python -m component_d.evaluate_semantics
python -m component_d.benchmark_reliability
python -m component_d.benchmark_optimizations
```

The result JSON records the full default configuration, fixture version, per-case outcomes and aggregate metrics. Cases include missing and invalid evidence, duplicate identities, distinct versions, numeric and conditional disagreements, historical periods, explicit multi-hop dependencies, and empty input. The fixture verifier uses labeled chunk IDs and is not a semantic model.

## Stage results

| Stage | Result | Interpretation |
| --- | --- | --- |
| 1 | 21 valid accepted, 1 invalid rejected, 0 false accepts or rejects | Duplicate count correct across 16 cases. Only one malformed example. |
| 2 | Original and reranked MRR 0.906, MAP 0.906, NDCG@3 0.914, precision@3 0.906, recall@3 0.938 | This small fixture offers little ranking pressure. Empty relevant sets score zero in the macro average. |
| 3 | Evidence recall 1.0, available mandatory retention 1.0, selected fraction 1.0 | No candidate reduction on these cases. Large constrained selections need separate labels. |
| 4 | Registry and temporal checks 1.0 on 21 assessments; 1 hash match and 1 mismatch | Synthetic registry membership and date checks only. Policy approval requires the team. |
| 5 | Precision, recall and F1 1.0 | Case-level presence of a potential conflict, including a nonmaterial historical difference. Numeric and conditional positive subsets each have one case. |
| 6 | Exact requirement extraction recall 1.0; mapping precision 1.0, recall 0.8; mandatory coverage 0.75 | Mapping is checked against fixture requirement/chunk pairs. The full pipeline uses explicit requirements, while extraction is evaluated separately. |
| 7 | Budget checks 16/16, 21 citations, source-span checks 1.0 | One constrained compression probe retained its protected sentence and reduced 24 tokens to 17. No human fidelity judgment. |
| 8 | Binary accuracy 13/16, 0 false sufficient cases, 16/16 schemas valid | Three expected-sufficient cases were conditional: multipart, comparison and conditional. Gate expectations matched the labeled subset. |

Ranking uses binary relevance, reciprocal rank, average precision, and discounted gain at 3. Precision uses the number of returned results up to 3 as denominator. Mapping precision and recall compare supported requirement/chunk pairs. A zero denominator is reported as null for aggregate ratios. Binary sufficiency treats conditional results as non-sufficient. The conflict metric is case-level, so it does not measure pair-level recall or materiality accuracy.

The separate A09 synthetic fixture reports lexical versus glossary MRR 0.50 versus 0.625, contradiction recall 0.333 for numeric rules versus 0.667 for literal rules, and requirement recall 0.50 versus 0.75 for the planners with fixture verification. These results use different fixtures and cannot be directly combined.

## Performance

Thirty synthetic full-pipeline runs per case on the local host, with a single traced memory sample per case. Timings below are descriptive and do not support production tail-latency estimates.

| Candidates / workers | Mean s | Median s | Std dev s | P95 s | Runs/s | Peak MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 / 1 | .000802 | .000748 | .000264 | .000951 | 1200.36 | .043 |
| 20 / 1 | .010647 | .010480 | .000762 | .011674 | 93.43 | 1.110 |
| 100 / 1 | .014285 | .014008 | .000777 | .015148 | 69.73 | 1.305 |
| 20 / 4 | .040248 | .031632 | .019519 | .072885 | 94.08 | 1.113 |

The benchmark reports stage medians, context tokens and throughput. For 20 candidates, conflict analysis median was .006755 seconds and context construction .000436 seconds. CPU concurrency did not materially improve throughput. The separate simulated provider benchmark reduced 24 calls to 4 with repeated keys. No confidence interval is claimed for these correlated local runs.

## Failure analysis and priorities

1. **High, evidence quality** — Three expected-sufficient cases remained conditional. Investigate relevance scoring and coverage qualification with independently reviewed examples before changing thresholds.
2. **High, evaluation validity** — Fixture support is an oracle and conflict positives are sparse. Obtain independently labelled examples, especially paraphrases, temporal exceptions and multi-hop links.
3. **Medium, performance** — Conflict analysis dominated the 20-candidate sample. Measure representative claim distributions and provider latency before changing comparison budgets.
4. **Medium, integration** — No live C/E integration, model calibration or production workload was tested. Validate the actual interfaces and collect representative load measurements.
5. **Medium, selection** — All candidates were retained in this small suite. Add independently labelled high-pressure selection cases to quantify lost evidence.

The results do not establish production readiness. Compression fidelity is a surface check on one example, not a human assessment. Stage 4 date labels are derived from explicit synthetic dates. No model performance or real-world authority labels are claimed.

## Verification and files

Baseline 355 tests passed with 6 warnings. Final suite 357 passed with 6 warnings. Compilation passed for 64 Python files and imports for 28 modules. The two new evaluation tests passed under hash seeds 1, 42 and 123.

Added `evaluation_cases.py`, `evaluate_comprehensive.py`, `COMPREHENSIVE_EVALUATION_RESULTS.json`, `tests/test_comprehensive_evaluation.py` and this report. Extended `benchmark_reliability.py` with mean, sample standard deviation and token counts.

Branch Component-D. Existing uncommitted changes preserved. No commit, push, merge or rebase was performed.
