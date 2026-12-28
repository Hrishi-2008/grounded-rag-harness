# Source compatibility review

Base 474dd1e · feature/component-e/source-compatibility · implementation 32906d2. Direct delivery to Component-E. No PR, CI or CodeRabbit run. No changes outside component_e/. The older retrieval branch's patch and all three affected paths were checked before deletion.

| Concern | Change and verification | Status and limits |
|---|---|---|
| Whole chunks only | sources.py and ingestion.py bind page labels, exact zero-based, end-exclusive protected Unicode slices and span digests. Long, repeated Telugu text and PDF page 12 survived replay. | Implemented and verified for sentence windows. Other excerpts require trusted approved_spans. Use separate references across pages. Context checks are conservative heuristics. |
| Ordinary text blocked | rails.py and publication.py allow exact quotations through plain-text JSON. Inequalities, labels, invoice numbers, masked text and HTTPS references passed execution and replay. Injection, markup and contact details failed closed. | Implemented and verified. Render as text with automatic linking disabled. Generated prose retains strict checks. |
| Visibility mistaken for authorization | controls.py and controller.py check the configured processing revision separately from current principal and grant revision. Mixed-classification, region and retention tests passed. | Implemented, awaiting external validation. Configure both Store and execute with the same Policy, for example Policy(revision="p1", require_snapshot=True). Leave providers empty for local use. |
| Table wording | ingestion.py and grounding.py derive wording from unique row labels, original headers and values. Repeated leave amounts and duplicate labels tested. | Partially implemented. Employee leave and two-column templates only. Other layouts retain full rows or are withheld. No guesses for footnotes, merged cells or ambiguous identities. |
| Uncertain OCR | grounding.py permits explicit descriptive_ocr for limited low-risk descriptions. Identical native evidence needs distinct trusted origin, document and file hash. Mirror, disagreement and salary tests passed. | Implemented, awaiting external validation of provenance. A's warning uses configurable mean 60/100. No confidence inferred. High-risk escalation still applies. |
| Slow and stale grants | dispatch.py bounds each lookup to one second. store.py validates before acquiring the writer lock and checks expiry inside. Replay checks current access outside the transaction. Slow resolver, competing writer and revision changes tested. | Implemented, awaiting external validation. Absolute cross-system atomicity requires a platform lease through delivery. |

Review found that strict output filtering discarded valid quotations, repeated OCR could lack independent provenance, and registry waits held the SQLite writer. The changes above address these issues while reusing the existing resolver and worker limit.

## Evidence

tests/test_refinement.py and tests/properties.py supplement the existing suite. Pytest and unittest each passed 67 tests with C installed, zero failures or skips. Hypothesis passed 200 generated cases. Production statement coverage 77.9%, branch coverage 71.4%, excluding tests, benchmarks, evaluation, comparison, validation and optional smoke scripts. Ruff, strict mypy and Gitleaks passed. Docker ran 150 synthetic requests with zero mismatches at 77.3/s, p50/p95/p99 35.5/96.6/135.2 ms. A's schema accepted PDF, DOCX, TXT, CSV and HTML fixtures. D serialization passed. No live upstream services tested.

## Team dependencies

A should confirm table semantics and warning scope. B must preserve canonical coordinates and representation identity. C needs nullable page transport. D must approve self-contained spans, scope and descriptive eligibility. Platform must supply current grants, stable independent origin IDs, policy revision and lease semantics. Optional protected_hash uses SHA-256 of protected page texts joined by two newlines, distinct from original bytes. No Component A edits required.
