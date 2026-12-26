# Stage 3 advanced evidence selection

## Initial assessment

The baseline suite passed 258 tests. Stage 3 already selected with lexical MMR,
mandatory-query overlap and document diversity. Parent expansion was optional,
version-checked and independently ranked. Stage 5 analyzed the Stage 2 retained
pool, including selected parents through the P0 conflict-pool correction.

The original selector repeatedly computed overlap against all selected chunks.
It lacked explicit similarity, parent-resolution and token-estimate budgets.
Authority was evaluated after selection, and Stage 2 adaptive pruning could hide
an approved source from Stage 3.

## Design and algorithms

- Incremental MMR caches bounded pair similarities and updates each candidate's
  maximum redundancy as selections change. Weighted mandatory-requirement hints,
  document, origin and version diversity contribute to utility.
- Numeric and negation differences reduce redundancy penalties and provide a
  small contrast hint. These are lexical hints, not contradiction judgments.
- Exact source identity remains document/version/chunk. Similar passages are
  never merged. Conflicting records with the same identity still fail.
- Adaptive stopping requires the minimum selection count, covered mandatory
  hints and low marginal utility. The configured top-k remains a hard maximum.
- Stage 3 uses approximate token costs and a small bounded cost penalty. It can
  retain a long mandatory or contrasting passage beyond the estimate and reports
  that overflow. Stage 7 owns actual packing and token enforcement. When a
  custom prompt renderer is supplied, Stage 3 leaves budgeting to Stage 7.
- Parent expansion is one hop, version-checked, deduplicated and bounded by
  candidate and resolver limits. Known cycles are reported; cyclic new parents
  are not expanded. All resolved, ranked parents remain visible to Stage 5,
  including parents below the selection threshold.
- Registry-backed authority hints have a capped weight and cannot bypass the
  relevance floor. A small reserve restores highest-policy-tier candidates
  removed by Stage 2 adaptive pruning. Stage 4 still owns authority evaluation.

## Algorithms deferred

Embedding clustering, semantic deduplication and learned selectors were deferred.
They require model evaluation and introduce additional latency and dependencies.
Lexical MMR and explicit source identities provide a transparent starting point.

## Resource behavior

Defaults bound selection candidates to 10,000, similarity calculations to 50,000,
parent resolutions to 32 and requirement hints to 64. Top-k is capped at 128.
Parent resolution uses the existing runtime retry, cache and provider limits.
Budget exhaustion produces selection warnings. Stage 5 retains the full ranked
pool plus expanded parents, independently of selected top-k.

With n candidates, k selections and a requirement hints, pair similarity work
is at most O(nk), capped by the configured comparison budget. Utility and token
fit checks add O(nka) work, with up to O(nk²) cached lookups for contrast
protection. Memory includes token sets, requirement hints and cached pairs.
Parent resolution can traverse known links, without recursive provider calls.

One synthetic run with `tracemalloc` enabled compared the original selector
with the new selector at top-k 8.

| Candidates | Original time / peak | New time / peak |
|---:|---:|---:|
| 100 | 0.025 s / 0.12 MiB | 0.027 s / 0.32 MiB |
| 1,000 | 0.157 s / 1.12 MiB | 0.285 s / 3.25 MiB |

The new selector used more time and memory on this fixture. Added checks and
cached pairs have a cost. These single traced runs do not establish production
performance. Measure representative workloads before changing defaults.

## Verification

- Baseline full suite **258 passed**, six warnings.
- Focused Stage 3 suite **16 passed**.
- Stage 1, Stage 2 and P0 regressions **107 passed**.
- Final full suite **270 passed**, six legacy E-adapter warnings.
- **48** Python files compiled in memory and **21** modules imported.
- Selection output matched across two Python hash seeds.

New tests cover diversity, distinct versions, duplicate identities, parent cycles
and mismatches, budget exhaustion, mandatory and contrast retention, authority
rescue and a low-scoring expanded parent reaching conflict analysis. An existing
tight-context regression initially failed and was corrected before the final run.

## Compatibility and limitations

The public `select_evidence` tuple interface remains available. The pipeline uses
an additive selection report and records metrics in decision details. No C/E
schemas changed. Stage 6 still verifies support independently, Stage 7 enforces
the real context budget, and Stage 8 retains its hard gates.

All quality tests use synthetic evidence. Authority hints depend on the supplied
registry and policy. Lexical contrast can miss paraphrases and can produce false
positives. Finite selection and comparison budgets cannot guarantee minority
or conflict recall. Production tokenizer behavior, model quality and domain
coverage remain unverified. Tests ran on a staged copy before publishing.
