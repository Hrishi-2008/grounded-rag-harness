# Stage 7 advanced improvements

## Assessment and changes

The original packer counted the final context, supported injectable tokenizers and retained citations. It could cut a claim mid-sentence, lacked explicit exclusion records and prioritized quote counts without distinguishing mandatory requirements.

The packer now reserves metadata space when using reserved budgeting, optionally checks counts against a second counter and fails on disagreement. Supplied counter failures propagate. The default word/punctuation counter remains approximate. Rendered prompts are checked against the generation reserve.

Ordering prioritizes material conflicts, mandatory support, other support, temporal eligibility, authority and relevance. Equal-priority groups are interleaved by document deterministically. This is a layout heuristic, with no measured model-specific position-bias benefit.

Extraction prefers whole sentences. Recognized numeric, temporal, negative and conditional sentences must be retained together or the passage is excluded. Abstractive rewrites require explicit enablement, a validator and retention of protected sentences. The pipeline avoids arbitrary fragments. Standalone callers without coverage or conflict reports retain the previous fragment behavior for compatibility.

Source offsets, inclusion reasons and exclusion identities are exposed. Overlap removal remains limited to matching document, version, page, section, parent and metadata. Stage 8 exposes traces and rechecks delivered support. Distinct versions remain separate.

## Verification

| Check | Result |
| --- | --- |
| Baseline | 318 passed, 6 warnings |
| New focused tests | 6 passed |
| Final full suite | 324 passed, 6 warnings |
| Compilation | 52 files passed |
| Imports | 21 modules passed |
| Hash seeds 1, 42, 123 | 6 tests passed per seed |

Two intermediate regressions involving overlap and token-count metrics were corrected. Existing Stage 5/6/8 and D-01/D-02 regressions pass in the full suite.

## Performance

Single traced synthetic runs with 100 and 1,000 records took 0.072 and 0.912 seconds, with peak traced allocations of 0.16 and 0.86 MiB. The approximate counter was called 302 and 3,002 times, taking 0.059 and 0.766 seconds respectively. These runs used a 500-token budget and delivered 38 items. Pipeline token counting also uses the existing runtime cache. Model tokenizer and compressor latency were not measured.

## Limitations

Surface protection cannot guarantee semantic fidelity. Abstractive validation depends on the supplied validator. If the budget cannot accommodate both sides of a conflict, exclusions are recorded and Stage 8 retains the conflict gate. Token accuracy depends on the caller supplying the matching tokenizer and prompt renderer. Live model quality, C/E integration and production readiness remain unverified.

## Files changed

- `config.py`
- `pipeline.py`
- `stages/evidence_models.py`
- `stages/stage7_context.py`
- `stages/stage8_packaging.py`
- `tests/test_stage7_advanced.py` (new)
- `STAGE7_ADVANCED_IMPROVEMENTS_REPORT.md` (new)

Branch remains Component-D. Changes are uncommitted and unpushed. Existing Stage 6 work is preserved.
