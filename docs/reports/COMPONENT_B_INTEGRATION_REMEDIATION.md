# Component B · Index, lifecycle and search

**Owner handoff** · B maintainer · [component-B at 81e2a38](https://github.com/epoch-nexus/grounded-rag-harness/tree/81e2a38c7cc7b396fe47928db4127a16c9d3e667/component_b/)  
**Scope** · Read-only review of the remote tip. No changes applied. P0 blocks integration, P1 blocks release, P2 improves maintenance.

## Current interface and neighbors

B imports A’s actual contract and combines it with IngestionManifest. The public store ingest call accepts a NormalizedDocument and a trusted manifest with required trust_level. It enriches, chunks, embeds, stages and activates data in Postgres. IngestResult distinguishes activation from duplicate. The read facade provides keyword and vector search, query embedding, scoped chunk/parent/neighbor reads and health. Search results nest a ChunkRecord under each ranked result.

A → B and C ↔ B. D and E need trusted lookups through a platform adapter. No evidence that either should read B tables directly.

## Work owned by B

1. **P0 · Fix idempotency before activating real data.** check_version compares original content_hash at document/version. ingest may return duplicate or activate staging before enrichment. Validate tenant, current access, policy and representation first. Keep duplicate suppression for identical accepted generations. Stage and replace changed protected outputs atomically. A changed ACL alone must invalidate access even without re-embedding. Reject stale retries. Include generation in chunk identity or use a scoped immutable mapping. The SQL key omits tenant. Require a proven globally unique document ID or migrate keys and references together.
2. **P0 · Preserve a verifiable source map.** Text children use page offsets, normalized text_hash and multiple source_block_ids. Table drafts render groups with zero offsets. Publish exact chunk digest, protected page/block intervals and table row-to-original-cell mapping. Distinguish rendered table text from A's row text. Resolve continuations back to the original table, page and row. Refuse an ambiguous mapping rather than return a plausible cell.
3. **P0 · Freeze the facade contract.** Provide C with fixtures for SearchContext, SearchResponse and the list returned by get_chunks. Maintain ACL intersection with group-prefixed principals. Unknown or unauthorized IDs remain indistinguishable. Enable authorized lookup by tenant, ID and revision for the platform adapter. Never return global filtered counts.
4. **P1 · Coordinate embedding rollover.** Expose the active model revision with query embedding or support a consistent read. Preserve B_EMBEDDING_VERSION_MISMATCH, B_TIMEOUT and retryable on errors. Emit request_id, index_version and timing. Ensure audit logs and parent expansion cannot expose concealed text.
5. **P2 · Packaging.** Replace sys.path mutation once A exports its schema. Isolate B database fixtures from C tests, and make migration readiness explicit at startup.

## Change surface and evidence

Paths refer to this snapshot. Proposed files are marked new. Regenerate derived artifacts only after contract approval.

- component_b/adapters/component_a.py:30–82,86–163, component_b/a_schema.py and component_b/contracts/{document,chunks,enums,search,errors}.py.
- component_b/store/ingest.py:46–61,92–115, component_b/store/writer.py:43–76 and component_b/store/migrations/002_tables.sql:1–65. Add a forward migration under component_b/store/migrations/ if approved. Review lifecycle/manager.py under component_b for activation, promotion and deletion.
- component_b/chunker/chunker.py:14,59–73,394–406,481–490,526–551 and component_b/facade/search.py:180–239,263–280,363–376,399–410,493–506,530–538,660–689.
- Root pyproject.toml, uv.lock, tests/conftest.py and contracts/schemas/ are B-branch artifacts. Coordinate any root edits with the lead. B tests include tests/test_component_a_adapter.py, test_facade.py, test_store.py, test_lifecycle.py and test_failures_and_versions.py.

## Prerequisites and compatibility

Adopt A's descriptor first. B owns SearchContext, SearchResponse, ChunkRecord and lifecycle. Ship versioned fixtures to C and registry consumers before changing a response. Reject legacy records missing mandatory authority data. Keep B’s Python ≥3.11 environment and ParadeDB extensions distinct from E’s optional lock. B includes A unchanged. B and C independently created tests/conftest.py with different content. Move B fixtures to a B-specific test root under lead coordination before combining trees.

## Tests to add or extend

- Test completed, partial and outcome inputs, missing and narrowed ACLs, tenant mismatch and the same vN reprocessed under a new policy. Verify staging recovery cannot reactivate old permissions.
- Run Postgres fixtures with both extensions. Check duplicate writes, simultaneous activation, delete/promote, crash after staging, active embedding change and denied parent access. Compare actual B records with C parser fixtures.
- Verify every emitted child maps to the correct exact source. Include split paragraphs, repeated table numbers, two-page continuations and zero-offset table drafts. Require stable IDs for identical inputs.

## Acceptance decision

No stale generation can be retrieved after replacement or withdrawal. Search and lookup enforce identical permissions. C can consume a genuine response without inventing metadata and E can resolve each approved span.

**Outside this assignment** — C owns its client translator and rank fusion. A owns source bytes and policy lineage. The platform owns authentication and leases. E owns publication.

See the [master blueprint](../MASTER_INTEGRATION_BLUEPRINT.md) for the field matrix and [risk register](../INTEGRATION_RISK_REGISTER.md) for release gates. Reported checks in existing READMEs are historical. Only the probes explicitly listed in the blueprint were performed here.
