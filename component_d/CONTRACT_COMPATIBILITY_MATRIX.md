# Component boundary compatibility

**Current snapshots and proposed v1.** C and E fields below describe the
inspected local branches, not approved shared contracts. The proposed contract
is documented in [Component integration contract](COMPONENT_INTEGRATION_CONTRACT.md).

| Boundary issue | C current | D current | E current | Impact and proposed treatment |
|---|---|---|---|---|
| Result envelope | Query ID, original query, strategy, status, reason, warnings, results, error | Request ID, query, upstream fields | Retrieval status and reference strings | E loses C fields. Wrap the complete C result and map query identity explicitly. |
| Attempts | Stateless latest result | Merge helper and attempt number | Context attempt and seen references, latest hits passed to D | E owns the pool and snapshots, calls D with the accumulated candidates. |
| Repeated IDs | Filters seen chunk IDs | Composite document/version/chunk key | Seen string set | ID-only filtering can hide versions. Agree composite seen references or global immutable IDs. |
| Conflicting records | No attempt history in response | Merge rejects conflicting content or location | No representation for conflicting records | Preserve snapshots and fail explicitly on conflicting same-reference records. |
| Versions | Item document_version is proposed | Versions remain distinct | Reference string only | Retain version in every citation and conflict; agree composite citation encoding. |
| Provenance | Item provenance and metadata dictionaries | Registered authority, recency and source findings | No source policy or provenance fields | Preserve full findings. D policy and registry require team approval. |
| Status | Completed, empty, exhausted, error | OK/error processing plus three evidence statuses | Sufficient, insufficient, error | Conditional cannot be represented. Use separate processing and evidence status in v1. |
| Citations | Chunk IDs and source locations | Multiple citation references and packed context | One assessment reference | Preserve all citations and resolve the full package by assessment ID. |
| Contradictions | Candidate passages | Claim pairs, versions, confidence, materiality | No conflict field in Assessment | E must inspect full conflict findings and retain material gates. |
| Missing requirements | Subquery IDs | Requirement matrix, partial and missing IDs | Missing strings | IDs alone lose support details. Preserve matrix and distinguish gaps from retrieval errors. |
| Context and tokens | Retrieval budget and candidate limit | Rendered context, token usage and count modes | No context budget in Assessment | Keep full usage and context, check against E's real prompt budget. |
| Errors | Structured code, message, retryable | ProcessingError adds stage | Retrieval and assessment error status | Preserve structured failure and retryability. E chooses bounded retries. |
| Incompleteness | Exhaustion reason and warnings | Skipped comparisons, truncated pools and warnings | No completeness field | Carry completeness and warnings in projection, full details in assessment. |
| Publication | No answer publication | Evidence package only | Versioned response segments, citations and verification | E owns verified publication. Current fixed fixture cannot consume general D packages. |

## Test evidence

`tests/test_integration_contract_v1.py` uses representative C dictionaries and
the inspected E field shapes. It verifies status preservation, attempt
merging, version identity, multiple citations, conflict and coverage retention,
canonical round trips, invalid versions and fields. Existing integration
fixtures exercise the legacy adapter. No C/E process or live publication
was invoked. Joint contract tests with actual producers and consumers remain
necessary.
