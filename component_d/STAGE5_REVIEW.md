# Stage 5 — Contradiction and gap detection

## A09 follow-up

Literal negation checks supplement numeric checks. Optional NLI can compare
unmatched subjects explicitly, with a potential false-positive tradeoff.
The A10 scheduler, comparison limits, provenance and incomplete-analysis
reporting remain in place. Real NLI inference was not executed. See
[semantic evaluation](SEMANTIC_EVALUATION.md) for measured fixture results.

## Earlier stage review

## A10 comparison ordering

**Partially improved.** Previously combinations of claims followed input
order. A long early chunk could consume the budget before later documents.
Claims retain document, version, chunk and sentence index. Extraction still
respects the per-chunk claim limit.

When the budget is smaller than the pair count, known subjects are visited
round-robin. Within each subject, cross-document numeric templates come first,
then other cross-document pairs and distinct versions of one document.
Known disjoint periods are deferred during these passes. Remaining same-subject
and original-order pairs fill unused slots. Unknown subjects and disjoint
periods remain eligible in the final pass. With a sufficient budget the
original complete ordering is retained. Pair orientation follows input order.
Priority probing is bounded and pair products are lazy.

Numeric templates are scheduling hints. Existing scorers, optional NLI,
confidence thresholds, temporal classification and provenance determine findings.
The skipped count remains total possible pairs minus evaluated pairs.
Ordering is deterministic for identical inputs and registry, and depends on
input order.

| Alternative | Decision |
|---|---|
| Subject grouping | Balances known subjects. Subject extraction and the existing optional resolver remain heuristic. |
| Cross-document and version priority | Exposes independent sources and version changes before within-source pairs. |
| Temporal relevance | Defers known disjoint periods during priority passes, then retains them in fallback. |
| Claim similarity | Exact numeric templates are a cheap hint. General semantic similarity needs a validated model. |
| Exhaustive scoring | Rejected because scheduling itself could become quadratic before applying the budget. |

The synthetic benchmark has six labeled numeric conflicts in later documents
after 12 unrelated claims. Old/new discoveries were 0/1 at budget 1, 0/3 at
budget 3, 0/6 at budget 6 and 0/6 at budget 12. These counts do not establish
real-world recall or precision. Run
`python -m component_d.tests.benchmark_stage5_ordering` from the repository root.
The ordering tests cover versions, dates, subject balance, zero and small
budgets, a 1,201-document pool, determinism and incomplete-analysis propagation.

Finite budgets, unknown subjects and paraphrases can still hide conflicts.
No real NLI or domain recall evaluation was performed for A10.

## Earlier stage review


## A10 comparison ordering

**Partially improved.** Previously `combinations(claims, 2)` exhausted the
budget in input order. Long early chunks could consume it before later
documents were examined. Claims retain their document, version, chunk and
sentence index. Extraction still respects `max_claims_per_chunk`.

When the pair count exceeds the budget, the scheduler groups known subjects
and visits subjects round-robin. Within each subject it prefers cross-document
numeric templates, then other cross-document pairs, then distinct versions of
one document. Known disjoint periods are deferred during these priority passes.
Remaining same-subject pairs and finally original-order pairs fill unused slots.
The final pass can include unknown subjects or disjoint periods. Pair orientation
remains in original claim order. With enough budget, the original complete order
is retained. Priority probing is bounded and pair generation is lazy.

Numeric templates are scheduling hints only. The existing scorer, optional NLI,
confidence threshold, temporal classification and provenance determine results.
`comparisons_skipped` remains the total possible pairs minus evaluated pairs.
The scheduler is deterministic for the same input order and registry. It is not
permutation invariant.

| Alternative | Decision |
|---|---|
| Plain subject buckets | Useful for balancing subjects, but within-document pairs can starve cross-document work. |
| Entity-aware grouping | Uses the existing optional resolver. Unknown or incorrectly parsed entities remain a limitation. |
| Cross-document and version priority | Selected to expose independent sources and changes across versions. Versions remain distinct. |
| Temporal relevance | Known disjoint periods are deferred, then remain eligible for the fallback pass. |
| Claim similarity | Exact numeric templates are a cheap hint. General semantic similarity would require a validated model. |
| Exhaustive pair scoring | Rejected for scheduling because it can itself require quadratic work before the budget applies. |

Synthetic benchmark: six labeled numeric conflicts in later documents, with
12 unrelated claims first. Original versus new discoveries were 0/1 at budget 1,
0/3 at budget 3, 0/6 at budget 6 and 0/6 at budget 12. These are counts out of
six labeled conflicts, not precision or real-world recall estimates. Run
`python -m component_d.tests.benchmark_stage5_ordering` from the repository root.
`tests/test_stage5_ordering.py` covers later sources, subject balance, versions,
temporal periods, zero and small budgets, a 1,201-document pool, determinism,
provider limits and incomplete-analysis propagation.

The strategy cannot guarantee recall under a finite budget. Subject extraction,
numeric template matching and available dates are limited. Unknown subjects,
paraphrases and late pairs can still be missed. No real NLI model or domain
benchmark was evaluated for A10.

## Earlier stage review

Decision — **Partially verified**. Rule-based analysis and provider interfaces
pass local tests. Real NLI inference remains blocked by unavailable model libraries
and model files.

| Technique and purpose | Implementation / correction | Configuration / dependency | Tests and evidence | Status |
|---|---|---|---|---|
| Claim extraction — retain source sentences | Added sentence-level claims with document/version references | max_claims_per_chunk | test_stage5_conflicts.py | Verified |
| Entity resolution — align subjects | Basic subject extraction and optional resolver | entity_resolver | Alias fixture | Verified for rules |
| NLI — classify entailment, contradiction, neutral | Local Transformers adapter and batched provider interface | Local model, explicit label indices | Fake NLI tests passed | Interface verified |
| Numeric checks — detect differing values | Compare otherwise matching statements | numeric_conflict | Numeric conflict test | Verified |
| Temporal comparison — distinguish periods and versions | Registry effective periods qualify conflicts | SourceRegistry | Temporal test | Verified |
| Gap detection — record missing assertions and limits | Structured evidence gaps | Claim limits | Empty/limit paths in report | Implemented |
| Conflict traceability — preserve both claims | Retain IDs, versions, text and materiality | ConflictReport | Broader-pool pipeline test | Verified |
| Bounded comparison — control work | Added comparison cap and skipped count | max_claim_comparisons | Zero-budget test | Verified |

Files — `stages/stage5_conflicts.py`, `stages/evidence_models.py`,
`pipeline.py`, `config.py`, `tests/test_stage5_conflicts.py`.
Stage tests — 5 passed. Full suite after Stage 5 — 95 passed.
Subject extraction is a limited rule-based baseline. Real NLI quality, entity
resolution quality and temporal conventions need evaluation on project data.
