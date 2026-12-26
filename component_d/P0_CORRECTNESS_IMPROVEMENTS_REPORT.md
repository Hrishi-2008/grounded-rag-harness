# P0 correctness improvements

## Scope and baseline

Component D, branch `Component-D`, baseline commit `60ce350`. Existing uncommitted
Stage 1 improvements were preserved. The baseline full suite ran before changes
and passed **207 tests** with six legacy E-adapter warnings.

## D-01 — Expanded parent conflict coverage

Stage 1 validates candidates and Stage 2 ranks a bounded pool. Stage 3 selects
from the adaptive pool and can resolve and rank additional parents. Stage 4
assesses selected sources, Stage 5 analyzes claims, Stage 6 checks coverage,
Stage 7 packs context, and Stage 8 decides sufficiency. Previously Stage 5 saw
only the pre-expansion ranked pool. Selected parents could therefore support
coverage without being compared for contradictions.

The pipeline now builds a deterministic union of ranked and selected evidence,
keyed by document ID, version and chunk ID. Existing entries retain their order.
Conflicting source records at the same identity fail explicitly. Selected parents
are appended once, and the existing bounded Stage 5 scheduler applies unchanged.
Skipped comparisons and claim limits continue to qualify sufficiency. Context
compression changes rendered text rather than introducing a new source.

## D-02 — Validation completeness

Stage 1 now reports `complete`, `degraded` or `incomplete`. Malformed optional
descriptive metadata can be omitted with a warning when it carries no explicit
identity fields. Evidence text and provenance are retained. Invalid provenance,
identity disagreements and malformed evidence remain material rejections. Any
rejected record makes validation incomplete.

Stage 8 receives the state and rejection counts. Incomplete validation prevents
unqualified sufficiency while valid evidence remains available. Existing hard
gates still take precedence, including missing mandatory support. Decision details
include the validation state, rejection counts and incomplete reasons. Optional
metadata degradation alone does not close the sufficiency gate.

## Modified files

- `pipeline.py`
- `stages/stage1_validation.py`
- `stages/stage8_packaging.py`
- `tests/test_p0_correctness.py` (new)
- `tests/test_stage1_integrity_properties.py`
- `tests/test_stage1_validation.py`
- `tests/test_stage8_packaging.py`
- `P0_CORRECTNESS_IMPROVEMENTS_REPORT.md` (new)

Existing tests that treated optional metadata as a material rejection were
adjusted to exercise invalid provenance instead. A new regression explicitly
checks optional metadata degradation. The prior E mapping test now checks the
qualified decision and explicit lossy conversion.

## Verification

The complete staged suite passed **216 tests**, with six legacy E-adapter
warnings. Nine new tests cover parent/child and cross-document conflicts, existing
parents, version mismatch, zero and exhausted budgets, material rejection,
missing mandatory evidence, optional metadata and complete input. Compilation
passed for 44 Python files in memory; 20 production modules imported successfully.
The final suite ran on a copy of the working tree before publishing the changes.

## Integration and limitations

No C or E source or wire schema changed. D can return qualified decisions more
often. The legacy E adapter requires explicit lossy conversion for conditional
results; full assessment envelopes preserve the new decision details. Actual
cross-component deployment and model quality remain unverified.

Finite comparison budgets still limit contradiction recall. Rejected evidence
is conservatively treated as material even when its relevance is unknown.
Optional metadata with identity fields is not automatically repaired. Parent
resolution remains optional and requires a matching document and version.
