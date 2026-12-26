# Component A · Ingestion and protection

**Owner handoff** · A maintainer · [component-a at 8de33b3](https://github.com/epoch-nexus/grounded-rag-harness/tree/8de33b369c1b13ec1aaa2ab0a39eb93b87a05abe/component_a/)  
**Scope** · Read-only review of the remote tip. No changes applied. P0 blocks integration, P1 blocks release, P2 improves maintenance.

## Current interface and neighbors

The upload service calls `ingest(file, request, settings, tracker, …)`. The request carries filename, source_id, source_ref, tenant_id, access_context and context_signature. A verifies trust, scans, parses five formats, protects text and records processing in SQLite. A completed v1.0 NormalizedDocument is the indexing input. HeldRecord and OutcomeRecord belong to intake control. Seven exported records crossed the B adapter with a test manifest. This exercise did not run scanners or OCR.

A → B. Platform supplies the file and signed intake context. E consumes A-shaped records indirectly through a trusted registry.

## Work owned by A

1. **P0 · Publish a representation descriptor.** Same bytes can reprocess under the same vN. Keep content_hash for original bytes. Export a versioned companion record keyed by tenant, document, version and ingestion_id with a distinct representation_id, exact protected-content digest, security/redaction/extractor versions and source lineage reference. Bind it to the released artifact via the trusted intake channel. A duplicate attempt must reference the prior artifact rather than manufacture a new one. Do not use a trace ID as lifecycle identity.
2. **P0 · Specify delivery eligibility.** Enforce the existing releasable predicate at export. Separate held, duplicate, partial and failed outcomes from the document stream. Preserve failed_pages, errors, warnings, extraction_method and per-block heading paths. Require an authenticated grant source. Document whether allowed_groups uses raw or prefixed group names. Visibility alone confers neither indexing rights nor provider classification.
3. **P1 · Stabilize coordinates.** Preserve ordered blocks and exact double-newline joins. Keep physical PDF numbers separate from optional labels. Record original table IDs, original data-row numbers, headers and unambiguous footnote scope. Mark unresolved merged cells and image gaps. Send the actual low-confidence warning without fabricating a score.
4. **P1 · Recovery.** Correlate an external indexing acknowledgement to the released representation. Keep A’s scan/extraction retries local and bounded. A B timeout must not trigger repeated ingestion or convert a protected document into a failure record. Log safe IDs and outcome codes only.
5. **P2 · Distribution.** Provide a schema-only artifact or generated JSON validation bundle so B can remove its top-level app path hack without importing A's scanner stack.

## Change surface and evidence

Paths refer to this snapshot. Proposed files are marked new. Regenerate derived artifacts only after contract approval.

- component_a/app/pipeline.py:119–138,190–231,284–292 and app/ingestion/version_tracker.py:77–90 under component_a govern release and reprocessing.
- component_a/app/schemas/{input,output,errors}.py, especially output.py:122–159,172–221 and errors.py:107 onward. Keep exported schemas and examples synchronized via component_a/scripts/export_contracts.py and export_pipeline_records.py.
- component_a/app/processing/{provenance,tables}.py and app/parsers/{ocr,csv_parser}.py under component_a supply origin, rows and page quality. Check the signed boundary in component_a/app/ingestion/receiver.py.
- component_a/tests/integration/test_pipeline.py, component_a/tests/contract/ and component_a/contracts/pipeline/ are the regression surface.

## Prerequisites and compatibility

A owns NormalizedDocument. Keep 1.0 stable because consumers forbid extra keys. Agree the companion schema with B first, then B persists it and D/E consume it through the registry. Ask the platform for lineage guarantees and a signed access vocabulary. Keep Python 3.11, Tesseract and pinned detector dependencies isolated. B already contains the exact A tree and commit. Avoid a second copy or a second implementation of the schema.

## Tests to add or extend

- Replay the seven exported records, plus held, signature failure, duplicate, partial and failed-redaction cases. Assert zero document deliveries on a blocked job.
- Reprocess identical bytes after a redaction policy change. Original identity stays stable, descriptor changes and stale text cannot be confused with the new representation. Check different tenants using the same source_ref.
- Compare Unicode, OCR and CSV logical rows before and after serialization. Preserve page warnings, placeholders, embedded commas and blank cells. Capture logs and verify they contain no protected text.

## Acceptance decision

Approve A’s handoff once B can distinguish duplicate from reprocessing, a rejected record never reaches indexing and fixtures round-trip with unambiguous locators. The current seven positive adapter probes cover only part of this gate.

**Outside this assignment** — B owns quarantine, normalization of group principals, index replacement and activation. The platform owns signatures, live permissions and classification. D owns sufficiency. E owns disclosure.

See the [master blueprint](../MASTER_INTEGRATION_BLUEPRINT.md) for the field matrix and [risk register](../INTEGRATION_RISK_REGISTER.md) for release gates. Reported checks in existing READMEs are historical. Only the probes explicitly listed in the blueprint were performed here.
