# Component D independent engineering audit

## Decision

**Architecture partially satisfied. Production readiness is unproven.** The local pipeline implements the eight-stage flow and has meaningful deterministic behavior. Several evidence-fidelity defects were corrected during this audit. Semantic quality, external integrations, operational telemetry and policy agreement still need validation. Passing tests alone does not establish the architecture's guarantees.

## Scope and method

Compared `Component_D.pdf` pages 1–16 with the implementation, and the ownership guide's Component D and boundary sections, particularly pages 7, 14–15 and 19–20. The guide labels its schemas illustrative and pending team approval. Read the stage code, contracts, adapters, runtime and tests independently of the existing reviews. Exercised the local pipeline and added regression tests. No Component C or E files were changed. No commit or push was made.

Permission isolation and security-focused verification were **not assessed**. This includes security verification of trusted integrity records. Obtain a separate qualified review before release. No live models, live C/E integration, provider quotas, production tokenizer, calibration dataset or production traffic were available for this audit.

## Architecture comparison

| Stage | Techniques and observations | Assessment |
|---|---|---|
| 1 Validation | Pydantic and per-record schema parsing, ID checks, normalization without replacing original text, metadata/version checks, exact deduplication and detection-only similarity flags. Canonical text and document/version/location constrain deduplication. Similarity defaults to lexical Jaccard and comparisons are capped. | Implemented with limits. Semantic similarity quality is unmeasured. Structured rejections are isolated per record. |
| 2 Reranking | Uses upstream BM25, bi-encoder and RRF signals without rerunning retrieval. Configured cross-encoder, LLM alternative, normalized fusion, batching and adaptive Top-K exist. Default is lexical baseline without a configured model. The broader capped pool is retained for Stage 5 after this audit. | Conditional. Real cross-encoder and LLM quality and model compatibility remain unverified. |
| 3 Selection | Relevance threshold, coverage preference, MMR, source preference, identity deduplication, optional independently ranked parent expansion and final Top-K. Parent references are checked against document/version. | Implemented with limits. Confirmed overlapping content is chiefly handled during Stage 7. Parent resolution requires a supplied resolver. |
| 4 Provenance | Source identity and version checked against a supplied registry, declared and registered authority kept separate, configurable hierarchy, date-based recency with explicit `as_of`. | Registry/date logic works on fixtures. Policy and registry data need team agreement. Hash/signature verification is unassessed. No live registry integration was exercised. |
| 5 Conflicts | Sentence-level claim extraction, subject normalization and optional entity resolver, optional NLI entailment/contradiction/neutral classification, numeric check, temporal qualification, corroboration and evidence gaps. Broader ranked pool is analyzed separately from selection. | Partial. Default numeric comparison only recognizes otherwise identical statements. Subject parsing and sentence splitting are heuristics. Model-backed semantic quality is unverified. |
| 6 Coverage | Early query decomposition and intent/entity extraction, later requirement/evidence matrix, optional NLI hypothesis adapter or caller verifier, weighted and per-requirement results. Quotes must occur in the supplied chunk. Missing mandatory requirements remain hard gates. | Partial. Explicit delimiters and simple patterns do not reliably decompose all natural-language conjunctions. Without a verifier, support remains unknown. |
| 7 Context | Approximate or injected token counter, instruction/query/generation reservation, ordering, exact boundary overlap removal, extractive selection, optional validated abstraction with extractive fallback and citations. Delivered text is rechecked after overlap or truncation. | Conditional. Actual downstream tokenizer and complete prompt overhead require integration testing. Compression can lose information under tight budgets. |
| 8 Packaging | Coverage and material-conflict gates, registered/current source policy, weighted score, optional calibration, explicit status and Pydantic package. Processing errors remain distinct from insufficient evidence. | Implemented with limits. Calibration is caller-supplied and unvalidated. E's provisional schema cannot represent the complete package. |

## Optimization audit

| Technique | Operational evidence | Remaining limit |
|---|---|---|
| Caching | Assessment-local LRU/TTL used for reranking, NLI/support, token counts and now compression providers. | No cross-run reuse or persistent invalidation. Provider identity is local to a run. Registry lookups are local mappings. |
| Retry | Runtime retries transient provider errors with bounded jittered backoff, including compression after this audit. | Providers must enforce their own timeouts and idempotence. No global retrieval retries. |
| Fallback | Opt-in lexical reranking fallback and extractive fallback when abstraction fails or is rejected. | No automatic cross-encoder-to-LLM alternative; agree approved fallback policy before deployment. |
| Rate limiting | Shared `ExecutionLimits` provides concurrency slots and global/per-provider rate scheduling when configured. | Limits are process-local and require provider quota configuration. |
| Monitoring | Stage timings, provider calls, cache hits/misses, errors, retries and throttles are returned as structured execution metrics. | No live logs, distributed traces, alerting or full operational dashboards were validated. |
| Batching | Reranker, NLI comparison and support-verifier interfaces receive ordered batches. | Real throughput and model batch limits remain unmeasured. |
| Bounded parallel processing | Stage 4/5 run independently; batch reranking uses bounded workers with batch-capable providers. Shared limits constrain provider calls. | Providers used concurrently must be thread-safe. Stage 5/6 batch iteration remains sequential within each assessment. |
| Thresholding | Relevance, support confidence, conflict confidence and decision thresholds affect their respective stages. Mandatory gates override scores. | Defaults are placeholders without project evaluation data. |
| Deduplication | Stage 1 exact matching, Stage 3 reference deduplication and Stage 7 exact overlap handling. Distinct versions remain separate. | No general semantic redundancy proof or full overlap reconciliation. Similarity alone does not delete evidence. |

## Findings and corrections

### A01 — Adaptive selection hid conflict candidates

**Severity High · Stages 2/5 · Fixed.** `pipeline.py`, `stages/stage2_reranking.py`.

Reproduce by ranking four passages with scores 1, .95, .9 and .1, with the first and fourth stating different sick-day counts. The old adaptive cutoff removed the fourth before conflict analysis. The pipeline now retains the full configured ranked pool for Stage 5 and applies adaptive truncation only to selection. Regression `test_adaptive_selection_does_not_hide_conflicts` checks the conflict and hard gate.

### A02 — Pool caps could conceal incomplete analysis

**Severity High · Stages 2/5/8 · Fixed.** `pipeline.py`, `stages/stage8_packaging.py`.

Set `rerank_pool_size=1` with two contradictory candidates and a supporting verifier. The second cannot be analyzed. The package now reports `ranked_pool_truncated`, emits a warning, marks analysis incomplete and prevents unqualified sufficiency. Increase the cap or reassess with a narrower candidate set. Regression `test_pool_cap_prevents_unqualified_sufficiency` checks the status and warning.

### A03 — Numeric checks were bypassed with NLI enabled

**Severity High · Stage 5 · Fixed.** `stages/stage5_conflicts.py`.

Compare otherwise identical statements containing 10 and 12 days with a provider returning neutral. Previously the numeric scorer did not run. Numeric checks now also run alongside NLI and can surface a threshold-qualified contradiction. Regression `test_numeric_check_remains_active_with_neutral_nli` checks the resulting conflict. Numerical comparisons still need domain evaluation.

### A04 — Overlap removal retained undelivered text for coverage

**Severity High · Stages 6/7/8 · Fixed.** `stages/stage7_context.py`, `pipeline.py`.

Pack adjacent chunks sharing a boundary phrase, then rely on the removed phrase as support for the later chunk. The old context item retained the full text even when its rendered text omitted the overlap. The item now records rendered text and coverage is rechecked after overlap removal. Regression `test_overlap_cannot_support_an_undelivered_quote` checks the missing requirement and insufficient status.

### A05 — Refinement collapsed document-local chunk IDs

**Severity High · Input adaptation · Fixed.** `adapters.py`.

Accumulate two documents with the same chunk ID and version. The old key omitted document ID and silently kept one. The key now includes document ID, version and chunk ID. Conflicting text or location for the same reference is rejected. Regressions `test_refinement_keeps_document_local_chunk_ids_distinct` and `test_refinement_rejects_conflicting_content_at_same_reference` verify both cases.

### A06 — Claim limits were not reflected in the completeness flag

**Severity Medium · Stages 5/8 · Fixed.** `stages/stage5_conflicts.py`, `stages/stage8_packaging.py`.

Set `max_claims_per_chunk=1` for a two-sentence chunk. The existing status rule avoided full sufficiency, but `analysis_incomplete` omitted this limit. The flag now includes claim truncation. Regression `test_claim_truncation_is_reported_as_incomplete` verifies it.

### A07 — Batch inference and compression bypassed intended execution policies

**Severity Medium · Stages 2/7 · Fixed.** `stages/stage2_reranking.py`, `stages/stage7_context.py`, `pipeline.py`.

Multiple reranker batches ran sequentially, and compression calls bypassed runtime retry/rate controls. Batch-capable scorers now use bounded workers when enabled. Compression and its validator use runtime controls. Regressions `test_batch_reranking_uses_bounded_parallel_workers` and `test_compression_provider_retries_transient_failure` exercise concurrency and transient retry. Providers must support concurrent calls.

### A08 — Abstraction could run despite retained extractive support

**Severity Medium · Stage 7 · Fixed.** `stages/stage7_context.py`.

With an over-budget chunk whose supporting quotes fit extractively, the prior code still called the compressor. It now keeps the extractive result when all known supporting quotes survive and the chunk has no recorded conflict. Regression `test_extractive_support_does_not_require_abstraction` verifies no compressor call. With no known quotes the code cannot establish that extraction retained all relevant information.

### A09 — Semantic correctness remains unvalidated

**Severity High · Stages 2/5/6 · Partially improved.** See
[semantic evaluation](SEMANTIC_EVALUATION.md).

The follow-up added optional glossary ranking, literal negation checks,
explicit unmatched-subject NLI comparison, conservative coordinated-query
planning and an extractive QA adapter. On a small hand-authored synthetic
fixture, ranking MRR rose from 0.500 to 0.625, contradiction recall from
0.333 to 0.667, and planner requirement recall from 0.500 to 0.750 with
a fixture verifier. These results do not establish semantic model quality.
Real models were not loaded or evaluated because the environment lacks the
required libraries and selected snapshots. Independent labels and held-out
domain evaluation remain necessary. Regression tests are in
`tests/test_semantic_a09.py`.

### A10 — Bounded comparison order can miss later pairs

**Severity High · Stage 5 · Partially improved.** `stages/stage5_conflicts.py`,
`tests/test_stage5_ordering.py`, `tests/benchmark_stage5_ordering.py`.

The original lexicographic order exhausted the budget on early claims. The
new scheduler balances known subjects and prioritizes cross-document numeric
templates, other cross-document claims and distinct versions. It defers known
disjoint periods during priority passes and retains a complete fallback order.
The existing scorer, NLI, thresholds, temporal classification and provenance
remain authoritative. The cap and skipped count remain unchanged.

Run `python -m component_d.tests.benchmark_stage5_ordering` to reproduce the
synthetic comparison. With six labeled later-document conflicts, old/new counts
were 0/1 at budget 1, 0/3 at budget 3, 0/6 at budget 6 and 0/6 at budget 12.
Tests cover multiple subjects and versions, dates, zero budget, large pools,
determinism and incomplete-analysis reporting. Finite budgets and imperfect
subject extraction still limit recall. No domain or real-model recall claim is
made. See [Stage 5 review](STAGE5_REVIEW.md) for strategy trade-offs.

### A11 — Policy, tokenizer and calibration validation

**Severity Medium · Stages 4/7/8 · Partially improved.**

Explicit source policy, prompt rendering and tokenizer interfaces are available.
Packaging checks rendered support and retains conflict findings. The offline
calibration harness evaluates a disjoint synthetic holdout without changing
production thresholds. Accuracy was 6/8 before and after fitting, and false
insufficient decisions increased from 1/4 to 2/5.

See [policy and calibration validation](CALIBRATION_POLICY_VALIDATION.md).
Approved source policy, the actual downstream tokenizer and prompt, and
independently labeled domain data remain unavailable. No production
calibration or exact downstream token count is claimed.

### A12 — Component contract mismatch

**Severity Medium · Boundaries · Partially improved, awaiting joint approval.**

The inspected C snapshot is stateless and E currently passes latest hits to
D. E's provisional assessment cannot represent conditional status, multiple
citations or full findings. The proposed D-side v1 envelope, decision
projection and C snapshot wrapper preserve these distinctions. The existing
merge helper retains per-attempt signals, rejects conflicting records and
distinguishes an exhausted attempt from the accumulated pool.

See [integration contract](COMPONENT_INTEGRATION_CONTRACT.md) and
[compatibility matrix](CONTRACT_COMPATIBILITY_MATRIX.md). Local contract
fixtures verify serialization and status behavior. C and E owners must
approve and implement their side, including version-aware seen references,
accumulation ownership and explicit decision branching. No live integration
has been verified.

### A13 — Operational evidence is incomplete

**Severity Medium · Shared runtime · Open.** `optimization/runtime.py`, `pipeline.py`, `tests/test_optimization.py`.

Inspect the returned metrics and compare with the guide's distributed observability and evaluation deliverables. Local counters do not provide deployment traces, alerts or measured quality/latency. Connect approved telemetry and run load and evaluation tests with real providers. Current tests exercise local limits and metrics only.

## Test quality and execution

Reviewed stage, contract, pipeline, optimization and integration tests. The suite checks concrete outputs, invalid schemas, distinct versions, source/date rules, mandatory gates, quote validation, bounded work and failures. Several tests use stub NLI/scorers or synthetic support callbacks, which establish orchestration and data handling. They do not establish semantic quality. The earlier compression test only checked budget compliance without asserting rewritten output. Added targeted regressions for the defects above without deleting or weakening existing tests.

The complete Component D suite was run after corrections with `python -m pytest -p no:cacheprovider -q component_d/tests` from the working copy. **144 passed**. Final repository verification is recorded in the master review. No live model or external integration tests were run.

The earlier repository-wide pytest run passed 135 tests. All 31 Component D Python files compiled in memory, core imports succeeded, and `pip check` reported no broken requirements.

## Release decision

Keep Component D in prototype status. Resolve A09–A13 with component owners and representative data, obtain the separate unassessed review, then repeat the full suite and live integration evaluation. Treat capped or incomplete analysis as qualified evidence and retain the full package for downstream consumers.
