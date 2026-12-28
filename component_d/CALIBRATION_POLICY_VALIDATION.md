# A11 policy, token and calibration validation

## Decision

**A11 partially improved.** The local interfaces and safeguards are tested.
No approved organizational source policy, downstream prompt/tokenizer or
independently labeled calibration dataset was provided. Production validation
remains open. The existing numeric defaults are provisional.

## Stage 4 — Source policy

The legacy ranking in `ComponentDConfig.authority_ranking` remains for
compatibility. It is a provisional example. Declared metadata never sets
registered authority. The registry is keyed by document ID and version and
must be supplied by the caller. Record identity mismatches raise an error.
Conflicting declarations and registry mismatches are reported in per-source
warnings. Versions and equal-ranked sources remain separate.

`AuthorityPolicy` accepts a policy ID, an explicit normalized level-to-rank
mapping, an optional external reference and an optional maximum age in days.
Lower ranks sort first and equal ranks are allowed. No organization-specific
hierarchy is supplied here. Pass it as `authority_policy` to `assess`.
`require_authority_policy_reference` can require a reference on the policy
used by supporting sources. A reference records caller-supplied information.
Its existence does not verify approval.

Recency is evaluated against the explicit `as_of` date. Effective and expiry
dates are inclusive. A future publication, expired period or configured
maximum age can make a source ineligible. Missing dates remain unknown.
`require_current_sources` requires a current result. The default does not
require current dates. Invalid dates and reversed effective periods are
rejected by the source record schema. Publication alone does not establish an
effective period. No version is automatically authoritative because its
identifier looks newer.

Tests cover ranking, unknown sources, conflicting declarations, missing and
invalid dates, age boundaries, distinct versions and equal-authority conflicts.
The wider team must supply and approve the source taxonomy, precedence,
registry ownership, date semantics and maximum-age rules.

## Stage 7 — Prompt and tokenizer

The default word/punctuation counter is approximate. `TokenizerCounter`
adapts a caller-supplied tokenizer with an `encode` method. Set
`add_special_tokens=None` for encoders that do not accept that keyword.
The pipeline reports approximate, provided or provided-tokenizer counting.
It does not certify the tokenizer against the downstream model.

Without a renderer, the budget subtracts the configured instruction reserve,
generation reserve and counted query. With `prompt_renderer(query, context)`,
the full rendered prompt is counted and must fit the window after the
generation reserve. The renderer must include the actual instructions,
metadata, chat formatting and query, and preserve the context text. The
configured instruction reserve is then diagnostic only and is not subtracted
again. The caller must use the same template and tokenizer downstream.
Special tokens and chat-template overhead require matching the real generator.

Context headers are counted, and final packed text is checked. Extractive
compression retains source spans. Abstraction requires a caller validator and
falls back to extraction on failure. A known conflicting chunk that cannot fit
is explicitly omitted with a warning instead of being rewritten. The complete
conflict report remains a Stage 8 input. Coverage is rechecked on delivered
text after compression or omission. Source findings retain a rendered flag
even for selected sources omitted from the final context.

Tests use an injected character encoder and deterministic prompt renderer to
check exact boundaries, overflow, reservations, invalid counts, citation
mapping, compression fallback and conflict gates. No actual downstream
tokenizer or prompt template was validated.

## Stage 8 — Scoring and decisions

The raw score is the weighted mean of coverage and mean relevance of delivered
evidence. Configuration supplies the weights, conditional and sufficient
thresholds and the mandatory-coverage threshold. Decision details expose
these values, the raw components, applied calibrator identity and policy
findings. Defaults are placeholders with no empirical justification.

Mandatory support must appear in the rendered citation items. Material
conflicts, missing mandatory support and failed source policy gates override
the score. Truncated pools, skipped comparisons, claim limits, absent conflict
reports, skipped coverage pairs and truncated context prevent unqualified
sufficiency. Calibrators cannot bypass these rules. A callable calibrator is
reported as applied, with validation marked unverified.

## Offline calibration framework

Run from the repository root

    python -m component_d.evaluate_calibration

The default synthetic fixture has 8 training and 8 holdout cases. It is
hand-authored and has no independent review. The fit uses 7 training cases
eligible for score-based decisions. Pooled adjacent violators fit a monotonic
estimate of full sufficiency from raw scores. Interpolation uses the fitted
knots. Hard-gated or otherwise ineligible cases are excluded from fitting
and remain in evaluation. The same Stage 8 decision rules classify holdout
examples. The fit is experimental and does not validate the conditional
threshold or establish calibrated probabilities.

| Holdout metric | Identity score | Synthetic fit |
|---|---:|---:|
| Decision accuracy | 6/8 | 6/8 |
| False sufficient / predicted sufficient | 0/1 | 0/2 |
| False insufficient / predicted insufficient | 1/4 | 2/5 |
| Correct conditional / predicted conditional | 2/3 | 1/1 |

The fit did not improve accuracy and increased false insufficient decisions
in this fixture. Do not deploy it based on these results.

To evaluate supplied data use `--dataset path.json`. The JSON object contains
`train` and `holdout` arrays. Each row contains `example_id`, `raw_score`,
`expected` (sufficient, conditionally_sufficient or insufficient),
`hard_gates` (an array of gate names), and `eligible_for_sufficient` (boolean).
IDs must be unique and disjoint. Override the existing thresholds with
`--conditional-threshold` and `--sufficient-threshold` for explicit experiments.
The framework does not select or change production thresholds.

For real validation, collect representative end-to-end cases with query,
source versions, evidence, rendered context, conflict and coverage findings,
raw score components and independent expert status labels. Include ambiguous
cases and failures. Separate training, tuning and final holdout by document
and query family. Measure false sufficiency and false insufficiency by domain,
review disagreements, and obtain team approval for thresholds and policy.
The current score-only fixture does not evaluate upstream semantic accuracy.
