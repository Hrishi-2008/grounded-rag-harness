# Component C · Permission-aware retrieval

**Owner handoff** · C maintainer · [component_C at 5c4755a](https://github.com/epoch-nexus/grounded-rag-harness/tree/5c4755a9944e3846a904a0381bbac1ae04f11262/c_retrieval/)  
**Scope** · Read-only review of the remote tip. No changes applied. P0 blocks integration, P1 blocks release, P2 improves maintenance.

## Current interface and neighbors

The actual remote is component_C. The older feat/component-c-retrieval tracking ref is stale. retrieve(request, kb, config) validates identities and budgets, plans keyword or hybrid searches, applies permission checks and rank fusion, and returns RetrievalResultSet. Its current ResultItem already permits null page numbers and carries block_id and location. The old D snapshot description is out of date.

E ↔ C for requests and results, C ↔ B for search. D consumes the result through E and returns gaps through E.

## Work owned by C

1. **P0 · Replace the assumed B calls.** Build a request-scoped adapter with immutable tenant, canonical principals, request ID and remaining milliseconds. SearchableKB passes a query, filter and k. B needs context first. Call keyword_search(ctx, text, k), embed_query(text) followed by vector_search(ctx, vector, k, embedding_version=…), and get_chunks(ctx, ids). Bind vector revision to the active embedding and reject rollover mismatch. Never keep identity in shared mutable backend state.
2. **P0 · Translate result shapes explicitly.** Unwrap SearchResponse.results, read hit.chunk.chunk_id, rank and finite score. Reject mismatched request IDs. Project metadata.access_control, acl_version, source_block_ids, locator, page_start/end and section_path into C's output. Serialize B enums and dates as JSON-compatible values. The default parser saw empty ACL and lost location on a nested input. Remove its fabricated v1 fallback. Preserve multi-block and multi-page ranges in a versioned extension. Never collapse them to one invented point.
3. **P0 · Own C's actual wire version.** Export one PDF and one non-PDF payload including both location keys even when null. Update D before requiring the new version. Keep lower-case strategy, ordered subqueries and authoritative document_version. Make the treatment of a missing block or malformed location explicit.
4. **P1 · Bound the complete attempt.** Use a single monotonic end time across searches and hydration. Translate BException to redacted ErrorInfo without interpolating raw backend exceptions. Preserve retryability and distinguish empty, exhausted and error. Keep header identity behind a verified gateway only. Test loss of one search leg and concurrent identities.
5. **P2 · Housekeeping.** Reconcile examples with the real B signature. Separate retrieval-only conftest and dev dependencies. Log strategy, durations and safe IDs only.

## Change surface and evidence

Paths refer to this snapshot. Proposed files are marked new. Regenerate derived artifacts only after contract approval.

- c_retrieval/adapters/b_adapter.py:44–84,126–166,177–238, c_retrieval/{kb,search,security}.py and c_retrieval/pipeline.py:22–46,51–113. Compare B’s component_b/facade/search.py:399,493,530,660 and component_b/contracts/{chunks,search}.py read-only.
- c_retrieval/{models,contract,assembly}.py, assembly.py:22–25, c_retrieval/{validation,refinement,planning,config,errors,tracing}.py and http_app.py:44–75 under c_retrieval.
- TEAM_INTEGRATION.md, pytest.ini, tests/conftest.py, tests/test_{kb_conformance,cross_component_contracts,component_a_alignment,permissions,refinement}.py. Coordinate root README.md and .gitignore with the lead.

## Prerequisites and compatibility

First obtain B’s stable response examples and the platform’s canonical group vocabulary. Publish C’s versioned examples next. D adopts them, then E tests the round trip. Preserve old PDF inputs only where no field is guessed. Core C needs Python ≥3.10 and the standard library. Keep FastAPI/OTel optional. The remote has an unrelated root. Require lead approval for a reviewed path import or separately planned history reconciliation. C's root pytest.ini can shadow B settings even if textual conflicts are resolved.

## Tests to add or extend

- Use the real B facade against the integration database. Compare exact ACL results for group:hr, raw hr, empty groups and a different tenant. Include missing parents and superseded records.
- Check all five formats through assembly and D strict decoding, including a date-valued B metadata field. Reject blank version, boolean page, duplicate IDs, invalid score and response request mismatch.
- Test exhausted deadline after embedding, backend outage, permission change during hydration, unseen-chunk refinement and no-progress termination. Exercise E’s ComponentC adapter with real B in addition to MockKB.

## Acceptance decision

Authorized results survive B → C → D with exact identities and coordinates. Unauthorized results never appear. B timeouts do not turn into empty evidence. C’s approved history can enter the integration line without displacing the repository README or B fixtures.

**Outside this assignment** — B owns SQL, embedding storage and permissions at rest. D owns its decoder and sufficiency. E owns retry decisions. The lead owns history reconciliation.

See the [master blueprint](../MASTER_INTEGRATION_BLUEPRINT.md) for the field matrix and [risk register](../INTEGRATION_RISK_REGISTER.md) for release gates. Reported checks in existing READMEs are historical. Only the probes explicitly listed in the blueprint were performed here.
