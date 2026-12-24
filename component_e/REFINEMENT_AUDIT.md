# Component E engineering audit

**Decision — ready for integration testing on Component-E.** Keep production traffic gated. The harness can check evidence, authorize model calls and commit verified answers. B's source mappings, D's claim-level decisions and a live authorization registry are still needed to establish end-to-end behavior. The HTTP entry points remain synthetic demonstrations.

## What changed for Component A

| Correction | Status and evidence | Boundary |
|---|---|---|
| 1. Source locations | Implemented and verified locally. A's actual NormalizedDocument model accepted fixtures for all five formats. The E tests exercised serialization and SQLite replay. | PDF requires its physical page. DOCX uses paragraphs, TXT lines, CSV rows and HTML an element reference. C's current result shape still types page as integer. |
| 2. Evidence checks | Implemented and verified locally. Eight legitimate examples passed, including a URL, inequalities, a zero-width character, an invoice number and 17,000 characters. Six adversarial or resource cases were blocked. | Evidence is inert JSON data. Inspection strips format characters and applies NFKC only to a temporary view. No offsets are calculated from that view. Strict request, candidate and publication checks can still withhold a quotation containing links or angle brackets. Detectors are heuristic. |
| 3. Classification | Implemented, awaiting platform validation. Tests cover different visibility and classification, unknown labels, mixed classes, region, retention and provider denial. | Grant.mapped accepts a trusted label map. The ingestion ACL is provenance. Current subjects, class, expiry, policy and representation come from the registry. All classes need permission. Provider settings are trusted declarations. |
| 4. Tables | Implemented for rectangular, unambiguous data. Tests cover repeated amounts, a comma inside a parsed value, neighboring cells, omitted values, changed headers and merge flags. | t1:r2:c3 identifies data row two, column three, one-based, header excluded. Column one identifies the row. E matches the complete original header/value row and refuses rewritten table claims. Blank targets, repeated row identities and ambiguous layouts are withheld. Owners must confirm this convention and supply merge metadata. |
| 5. OCR | Partial. Warnings, mixed extraction and incomplete coverage prevent direct publication. Tests reject even duplicate copies of a low-confidence date, duration, amount, percentage or eligibility statement. | A uses mean word confidence on 0–100 with configurable default 60. E consumes warning codes. It does not estimate a score. Uncertain descriptive content is also withheld. D may reassess against reliable evidence. Automated independence testing and qualified OCR summaries remain open. |
| 6. Current access | Implemented, awaiting external validation. Revocation during generation, changed group, tenant, expiry, policy, text, representation, deletion and lookup outage all deny disclosure. | Every lookup must check current membership for the authenticated principal. E cannot guarantee atomicity between a remote permission change and SQLite commit or network delivery. A registry lease or consistent snapshot is needed to close this race. |

### Identity and coordinates

Use ingestion.from_document only with validated A v1 records and a current Grant. The resolver must bind the exact tenant, document, chunk and representation to that grant. Never take a grant or an identity from model output. A's content_hash identifies original bytes. E hashes the exact protected chunk separately and can compare it with an expected chunk_hash. A digest covering source metadata, provenance, classification, policy and coordinates invalidates stale receipts. It is an integrity check inside a trusted database, not a signature.

Offsets are zero-based Unicode code points with the end excluded. Only whole protected chunks are eligible. Consecutive blocks from one logical page retain their order, headings and double-newline joins. A selected table row is its own chunk. Partial spans, cross-page stitching and guesses from flattened text are unsupported. Existing public PDF citations require a fresh canonical lookup and exact page, version and text digest. Legacy records cannot distinguish identical-text reprocessing without a registry revision. Use versioned grants for new integrations.

## Execution review

All named test modules passed locally. Paths below are relative to component_e.

| Area | Finding and action | Tests and remaining constraint |
|---|---|---|
| E1 | contracts.py bounds query and idempotency key before storage. Store fingerprints query, expiry and subjects. | test_store, test_controls. Platform authenticates the principal and supplies the resolved query. No independent language classifier. |
| E2 | store.py retains version fencing, journal and atomic terminal write. Reviewed failure rollback and restart recovery. | test_store, test_infrastructure. SQLite remains a single writer. Schedule recovery externally. |
| E3 | store.py checks database-wide, tenant and user active counts in one transaction after duplicate detection. gateway.py uses thread-safe admission and rate accounting across event loops. | test_compatibility, test_infrastructure. Database limits require the same file. Gateway capacity and RPM are local to the instance. Reconcile uncertain bills externally. |
| E4 | controller.py bounds duplicate retrieval, gaps and one optional D reassessment. No silent truncation. | test_controls, test_compatibility. D must supply repack and a new revision using retrieved IDs. E cannot assess unexplored facets itself. |
| E5 | rails.py, controls.py and sources.py separate document inspection, access and processing permissions. | test_rails, test_compatibility, check_optional. Presidio recognizers and a limited Colang denial flow require explicit wiring. No claim of comprehensive injection protection. |
| E6 | controller.py and integrations.py record route, withheld evidence, verifier and repair reasons, timing and evidence digests. | test_infrastructure and in-memory OpenTelemetry smoke. External export and dashboards untested. Restrict access to digests. |
| E7 | routing.py checks each class against eligible models. Exact extraction remains first. | test_infrastructure, test_compatibility. D owns relevance and authority. Explicit required terms constrain scope. No independent routing accuracy estimate. |
| E8 | gateway.py rechecks permissions after admission, protects remaining time and rejects saturation. | test_infrastructure and Gemini comparison. No cross-host limiter or persistent connection pool. Buffered responses cannot measure first-token latency. |
| E9 | grounding.py sends only the named requirement, checked question, terms and approved source text. Duplicate JSON keys fail. | test_grounding, comparison. Prompt v2 asks for ordered IDs after a wrong citation in the first trial. |
| E10 | grounding.py checks premise hashes, terms, units, protected placeholders, table rows and extraction quality before accepting claims. assessment.py checks D envelope identity against an explicit map. | test_delivery, test_compatibility, validation. Exact quotations depend on D's relevance decision. Model independence and domain calibration remain unproven. |
| E11 | controller.py skips repairs of conflicts, protected contexts, dependency failures and missing escalation. Rechecks changed claims. | test_grounding. One targeted retry at most. Repair success, unnecessary repairs and cost distributions remain unmeasured. |
| E13 | grounding.py filters numeric and polarity conflicts before dependency closure. publication.py assembles approved segments first. | test_compatibility, test_grounding. Pattern checks cannot detect every semantic contradiction or combined implication. |
| E12 | sources.py and store.py restore structured references and recheck live sources before commit and replay. | test_infrastructure, test_grounding, test_compatibility. Resolver calls must be bounded by the platform. A slow lookup inside the commit transaction can block other writers. |

## Measurements

- Python 3.12.13 pytest with C available passed 62 tests and 13 subtests, zero failures or skips. Statement coverage was 80% including tests and optional scripts. Python 3.14 unittest passed the same 62 tests. Ruff and strict mypy passed. A separate Hypothesis run passed 300 Unicode end-offset examples. No import-linter contract was configured.
- Actual interfaces exercised from temporary read-only source snapshots include A 8de33b3 schema validation, C 1ba085f retrieval with MockKB, and D 60ce350 assessment serialization and deserialization. No live A-to-D service pipeline ran. The E-owned cases in tests/test_compatibility.py cover INT-01–11, 13–28 and 29. Revocation during generation covers INT-12. test_controls covers deadline termination for INT-30.
- Local pinned MiniLM ONNX used six calibration pairs and a separate 510 synthetic pairs. At 0.99 the guarded verifier accepted 215/215 supported and 0/295 unsupported, with 0 false refusals. Raw NLI also accepted zero unsupported cases. Raw median 2.33 ms and p95 2.76 ms. The nine-case number-only baseline made four errors versus zero with E. Eighty templated privacy and injection checks were blocked. Evidence false positives were 0/8 on the narrow legitimate fixture set.
- These cases reuse templates and have engineering labels. A one-sided 95% upper bound with zero errors would be about 1.01% for 295 **independent** negatives. These observations do not satisfy that assumption. The 2% production target is unproven. Obtain at least 149 independent, adjudicated negatives with zero acceptances for that bound, plus representative positives and multilingual cases.
- Local four-worker SQLite benchmark, 15 scenarios repeated 50 times, 750 requests, zero disposition or checked-content errors. Throughput 173.58/s. p50 17.09 ms, p95 39.23 ms, p99 47.61 ms. Peak process RSS 36.5 MiB. Isolated Python 3.12 Docker run without network, 150 requests, zero errors, 83.03/s, p50 34.32 ms, p95 76.86 ms and p99 103.12 ms. Neither benchmark uses hosted inference.
- Gemini 3.1 Flash-Lite synthetic paired trial. First generation took 3825 ms, returned a mismatched citation and used 87 input and 48 output tokens. Its judge timed out. After the prompt change the basic candidate exactly matched text and citation in 981 ms, 107/40 tokens. Same-model judge accepted in 1565 ms, 95/41 tokens. Full E replay of that candidate with the loaded local verifier committed the exact answer and citation in an additional 9.65 ms. Configured estimates were 94, 87 and 86 micro-USD for the three completed calls. One of four attempts timed out with unknown billing. One paired pass cannot establish comparative accuracy. Production grounding, citation accuracy, coverage, false refusal, failure rate, cost, TTFT and TPOT remain unmeasured.
- Gitleaks found no secrets under component_e. pip-audit reported [CVE-2026-137940](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) in optional Pillow 13.0.0 with no listed fixed version. E does not run ImageMath or ingest images. Isolate optional dependencies and rescan before release.

### Reproduction

From the repository root put the read-only C package parent on PYTHONPATH. Run these commands with Python 3.12 and the optional environment described in README.md for the last two checks.

```sh
python -m unittest discover -s component_e/tests
ruff check component_e
mypy --strict --python-version 3.11 component_e
python -c 'from component_e.benchmark import run; print(run(50))'
python -m component_e.evaluation
python -m component_e.check_optional
python -m component_e.validation /path/to/e-nli
```

The separate opt-in comparison command is `python -m component_e.comparison /path/to/e-nli`. It reads the ignored local credential and makes two billable synthetic calls. It prints aggregate results only.

## Next decisions

1. **Platform** must authenticate, resolve current membership and lifecycle, supply authoritative class mappings, revision, region, retention and bounded lookup time. Confirm revocation consistency and external cost reconciliation.
2. **A** should confirm representation revision, table row identity, merged-cell signals and warning propagation. Keep original, normalized and chunk digests distinct.
3. **B** must preserve exact canonical chunk bytes, block order, table coordinates, version and representation. Its implementation was outside scope.
4. **C** must agree on nullable pages through the result wire shape and pass stable IDs and provenance.
5. **D** must bind each requirement to the question, approved spans, applicable terms, authority, dependencies and revision. Confirm how reassessment and independent corroboration are returned. Without this map the D adapter withholds a sufficient decision.
6. **E** should collect an independently labeled workload before tuning verifier thresholds or parallel inference. GPU infrastructure, speculative decoding and additional caching remain deferred. No new runtime dependency or service was introduced.

## Git scope

Based on Component-E 34768d4 after the user's merge of PR #8. Local branch feature/component-e/source-integrity groups d423616 for source and permission checks, 39481e4 for handoff tests and experiments, and this report. Delivery is by direct merge into Component-E. Only component_e paths changed in this refinement. The earlier branch difference from main also includes .github/workflows/component-e.yml, unchanged here. No PR, CodeRabbit run, GitHub CI request, deployment or main merge belongs to this work.
