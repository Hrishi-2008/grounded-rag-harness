# Component B: metadata, chunking, embeddings, index, search

Turns clean documents from Component A into a searchable, versioned, permission-aware knowledge
base in Postgres (pgvector for vectors, ParadeDB `pg_search` for BM25). Component C reads it
**only** through `component_b.facade`. The full design is in `docs/component_b.md`.

Rules that never bend: no LLM calls anywhere in B (the embedding model is the only ML); the
permission filter is built by the facade and cannot be turned off; a missing ACL means
quarantine; the same input and config give the same chunks and the same IDs.

```
A's NormalizedDocument + manifest
  -> M1 enrich -> M2 chunk -> M3 embed -> M4 write (STAGING) -> M5 activate (ACTIVE)
                                                                   |
Component C  --SearchContext-->  facade (M6)  -->  Postgres  <-----+
```

## Run it

Python 3.11, [uv](https://docs.astral.sh/uv/). On Windows without `make` use `./scripts/dev.ps1 <task>`.

```bash
make install                       # uv sync: venv, runtime and dev dependencies
docker compose up -d --wait        # paradedb/paradedb:0.28.4-pg17 on localhost:5433
python -m component_b.store.migrate   # applies component_b/store/migrations/*.sql in order
make test                          # or: uv run pytest tests/component_b (needs Docker)
make lint
make eval                          # retrieval eval for chunk sizes 128 / 256 / 384
```

| Setting | Default | Meaning |
| --- | --- | --- |
| `B_DATABASE_URL` | `postgresql://postgres:postgres@localhost:5433/component_b` | ingestion and lifecycle |
| `B_FACADE_DATABASE_URL` | falls back to `B_DATABASE_URL` | facade connection; should be a login role `IN ROLE b_facade` (checked at startup, `docs/component_b.md` section 29) |
| `B_TEST_DATABASE_URL` | unset | run the tests against an existing migrated database instead of a container |
| `HF_HUB_OFFLINE=1` | unset | use the cached embedding model without network |

Other commands: `make schemas` (re-export JSON Schemas to `contracts/schemas/` after changing a
contract), `make fixtures` (rebuild `tests/component_b/fixtures/component_a/`), `python eval/label.py`
(rewrite `chunk_ids` in `eval/golden.jsonl` after a chunker change),
`python scripts/reembed.py --help` (model upgrade dry run).

`facade.check_ready()` says whether the database may be searched (extensions, migrations, active
embedding, facade grants). Until it passes, reads are refused and `health()` reports `not_ready`.
Run `python -m component_b.store.migrate` after upgrading: migration 010 is required.

B does not import Component A: its schema is a temporary pinned copy in
`component_b/upstream/a_contract/` (section 28). `python scripts/packaging_smoke.py` proves the
wheel installs and runs on its own.

## Add a document

A's `NormalizedDocument` JSON plus a small manifest of business labels:

```python
from component_b.a_schema import NormalizedDocument
from component_b.contracts import IngestionManifest
from component_b.store import ingest

record = NormalizedDocument.model_validate_json(open("handbook.json", encoding="utf-8").read())
manifest = IngestionManifest(
    trust_level="approved",  # approved | draft | external | archived (required)
    owner_department="HR",
    effective_date="2026-01-01",
    source_path="/hr/policies/handbook.pdf",  # folder rules give doc_type "policy"
    # access_control=["group:hr"],      # optional: can only NARROW A's allowed_groups
)
result = ingest(record, manifest)  # dsn defaults to B_DATABASE_URL
print(result.state, result.outcome, result.chunks)  # ACTIVE activated 4
```

- ACL comes from A's `access_context["allowed_groups"]` (stored as `group:<name>`), intersected with
  `manifest.access_control` when given. An empty result raises `B_ACL_MISSING` (quarantine).
- `ingest` validates first (tenant match, completed, security passed, ACL, trusted manifest), then
  decides on the **generation** of (tenant, document, version): the same generation again is a
  no-op (`status == "duplicate"`, `code == B_DUPLICATE_VERSION`, nothing written, not even
  embedded). A changed protected text, ACL, trust level, doc type, effective date or policy
  version is a new generation that **replaces** the live one in one transaction
  (`status == "replaced"`, `previous_generation_id` set); a narrowed ACL cuts off the removed
  group on the very next search and reuses cached embeddings. An input whose
  `provenance.ingested_at` is older than the live generation raises `B_STALE_GENERATION`, and so
  does bringing back a replaced generation without a strictly newer one. See "Generations" below.
- A new `document_version` of the same `document_id` supersedes the old one atomically; an older
  `effective_date` than the active version is stored but not made latest (`flags` has
  `effective_date_older_than_active`).
- Change permissions without re-embedding: `lifecycle.update_acl(conn, "DOC001", ["group:hr"])`.
  Delete: `lifecycle.delete(conn, "DOC001")` (rows go with `purge_deleted`).
- **Deleting the latest version** (`delete(conn, "DOC001", "v2")`) promotes, in the same
  transaction, the most recent non-deleted SUPERSEDED version (newest `effective_date`, then newest
  ingest) back to ACTIVE + latest; `result.promoted` names it. No such version: the document has no
  searchable version. Deleting a SUPERSEDED version, or all versions at once, promotes nothing.
- `ingest` returns a final state. A failure raises `BException` **and** is stored (next section).

## Generations

A generation is one indexed rendition of `(tenant_id, document_id, document_version)`. Its
`generation_id` is a sha256 over `tenant_id`, `document_id`, `document_version`,
`protected_digest` (the protected page texts B indexes, not A's original-bytes `content_hash`,
which is stored as `original_content_hash`), `acl_digest`, `policy_digest` (trust level, doc type,
effective date, A's security and redaction policy versions), `chunker_version`,
`embedding_version` and `representation_id` (null until A sends a descriptor).

`IngestResult(status, generation_id, previous_generation_id, error)`: `activated`, `duplicate`,
`replaced`, `rejected`, `quarantined`. Errors are raised as `BException`; pass
`raise_errors=False` to get them back as `rejected` / `quarantined` results. Keys include the
tenant: the same `document_id` in two tenants is two documents. `chunk_id` and `parent_id` hash
tenant and generation, so they differ between generations and are identical for identical ones.
Admin functions (`activate`, `delete`, `update_acl`) take `tenant_id=`; without it the
`document_id` must exist in one tenant only. Staging rows of other generations (a crash left the
old ACL there) are discarded, and `activate(..., expected_acl_digest=)` refuses them.
Migration `008_generations.sql` documents the key change and its rollback.

## Citing a source

`get_origins(ctx, chunk_ids)` returns a `ChunkOrigin` per chunk: ordered segments that map each
part of `chunk.text` to A's page text (`text`), to one cell of one of A's original tables
(`cell`), or mark it as B's own text (`rendered`: never cite it). Offsets are Unicode code points.
Table chunks have `char_start`/`char_end` null. Contract: `contracts/schemas/ChunkOrigin.schema.json`,
examples in `contracts/fixtures/b_origin/v1/` (regenerate with
`python scripts/make_origin_fixtures.py`); details in `docs/component_b.md` section 25.

## Failed documents

`QUARANTINED` (no ACL, bad metadata), `EMBED_FAILED` and `INDEX_FAILED` (write error or failed
post-write check) are rows in `documents` with `error_code`, `error_message`, `error_stage`,
`error_retryable` and `failed_at`. The message is built from ids, stage and exception class: it never
contains document text. They have no ACTIVE/SUPERSEDED chunks, so they are never searchable.
Ingesting the same version again replaces the failed row; a failed attempt never touches a live
(ACTIVE, SUPERSEDED, DELETED) version. Rejections that are not failure states
(`B_INPUT_INVALID`, `B_STALE_GENERATION`, ...) are only raised.

- `lifecycle.list_failed(conn, tenant_id)`: the tenant's failed documents, newest first (admin
  function; the facade role cannot read `documents`).
- `facade.health().documents_by_state`: document count per state, e.g.
  `{"ACTIVE": 41, "QUARANTINED": 2, "EMBED_FAILED": 1}`.

## Re-embedding and ingestion

`ingest` writes the vector of the **active** embedding version (`index_config['active_embedding']`)
and, while a backfill runs, also the **pending** one (`index_config['pending_embedding']`, set and
cleared by `scripts/reembed.py`). So a document ingested after a switch, or during a backfill, is
found by `vector_search` with the new version. `activate` refuses a version that lacks the active
vector (`INDEX_FAILED`, retryable). `reembed.py --rollback` refuses while chunks lack the built-in
vector (`--force` overrides).

## Public API: `component_b.facade`

Everything takes a `SearchContext` first, built from the **gateway's verified identity** (never
from the user's message). `principals` must be canonical (`group:hr`, `user:ravi`, `role:engineer`);
anything else is `B_INVALID_REQUEST`. Versioned contract: `docs/component_b.md` section 26; recorded
examples: `contracts/fixtures/b_facade/v1/`.

```python
from component_b import facade
from component_b.contracts import SearchContext

ctx = SearchContext(
    tenant_id="TENANT_ACME",
    principals=["group:all-employees", "group:eng"],
    request_id="REQ-7f3a",
    deadline_ms=2000,
)

vec = facade.embed_query("annual leave entitlement")
vector = facade.vector_search(ctx, vec, k=30, filters={"doc_type": ["policy"]})
keyword = facade.keyword_search(ctx, "annual leave entitlement", k=30)
```

| Function | Returns | Notes |
| --- | --- | --- |
| `embed_query_versioned(text)` | `QueryEmbedding` | `{vector, embedding_version}`, the active version read once from the database |
| `embed_query(text)` | `list[float]` | same vector without its version; prefer the one above |
| `vector_search_text(ctx, query_text, k=30, filters=None)` | `SearchResponse` | embeds and searches under one reading of the active version: never mismatches |
| `vector_search(ctx, query_vector, k=30, filters=None, *, embedding_version=None)` | `SearchResponse` | cosine, best first; wrong dimension or version: `B_EMBEDDING_VERSION_MISMATCH` (retryable: embed again) |
| `keyword_search(ctx, query_text, k=30, filters=None)` | `SearchResponse` | BM25 over context header + text |
| `get_chunks(ctx, chunk_ids)` | `list[ChunkRecord]` | request order; unknown and forbidden ids are both absent |
| `get_parent(ctx, chunk_id)` | `ParentChunk \| None` | None unless the child and every other chunk of its section are readable |
| `get_origins(ctx, chunk_ids)` | `list[ChunkOrigin]` | source maps; same permission filter as `get_chunks` |
| `get_neighbors(ctx, chunk_id, before=1, after=1)` | `list[ChunkRecord]` | same section, by ordinal, anchor excluded |
| `lookup_by_revision(ctx, items)` | `RevisionLookupResponse` | for the platform registry: record + source map of exact generations, allowed items only |
| `check_ready()` | `Readiness` | may the database be searched, and if not why |
| `health()` | `HealthStatus` | active embedding version, counts by status, index status (`ok`/`degraded`/`not_ready`/`down`) |

- **Filters** (`SearchFilters`): `doc_type`, `trust_level`, `effective_on`, `include_superseded`.
  They only narrow. Any other key (for example `access_control`, `tenant_id`) is rejected with
  `B_INVALID_REQUEST`. `include_superseded=True` adds older versions of documents the caller can
  already read.
- **Always applied inside the SQL** and checked again in Python: `tenant_id`, ACL overlap
  (`access_control && principals`), `status`, latest version, active embedding version.
- `SearchResponse.filtered_out_by_acl` is always `null`. Empty result = `status: "ok"`, `results: []`;
  results are never padded. Vector and keyword lists are separate; fuse them in C (RRF).
- `ctx.deadline_ms` covers the whole call: what is left becomes the `statement_timeout` of each
  query, and an answer ready after it is not returned (`B_TIMEOUT`).
- Every `SearchResponse`, `RevisionLookupResponse` and facade error carries `request_id`,
  `index_version` and `took_ms`.
- For restricted users the vector search uses pgvector iterative scans and, if HNSW is still short,
  completes the list with an exact scan, so `k` results come back whenever `k` are allowed.
- Responses validate against `contracts/schemas/*.schema.json`.

## Error codes

Raised as `component_b.errors.BException` carrying a `BError` (`error_code`, `message`,
`retryable`, `stage`, `document_id`, `document_version`, `resulting_state`).

| Code | Raised by | Retryable | Meaning |
| --- | --- | --- | --- |
| `B_INPUT_INVALID` | adapter, lifecycle | no | A's record is wrong, or a lifecycle call named an unknown document |
| `B_UPSTREAM_INCOMPLETE` | adapter | no | A's status is not `completed` |
| `B_SECURITY_NOT_PASSED` | adapter | no | A did not finish scanning |
| `B_ACL_MISSING` | M1, `update_acl` | no | no readable principal: quarantine / empty ACL refused |
| `B_METADATA_INVALID` | M1 | no | unknown trust level, bad date: quarantine |
| `B_CHUNK_INVARIANT` | M2 | no | a chunk breaks an invariant: a bug in B |
| `B_SOURCE_MAP_AMBIGUOUS` | M2, M4 | no | a chunk cannot be mapped to exactly one source; `INDEX_FAILED`, nothing activated |
| `B_EMBED_FAILED` | M3 | yes | model error after 3 attempts (`EMBED_FAILED`) |
| `B_INDEX_WRITE_FAILED` | M4, M5 | yes | write rolled back, or post-write check failed (`INDEX_FAILED`) |
| `B_VERSION_CONFLICT` | (none) | no | no longer raised: the same version with other content is a new generation |
| `B_STALE_GENERATION` | M4, M5 | no | input older than the live or staged generation (`provenance.ingested_at`), a replaced generation without a newer input, or a staged generation with an older ACL; nothing is written or activated |
| `B_DUPLICATE_VERSION` | `ingest` | n/a | same generation already stored: no-op (info on the result, not raised) |
| `B_INVALID_TRANSITION` | M5 | no | the state machine does not allow that transition |
| `B_CONTEXT_REQUIRED` | facade | no | no `SearchContext`, or no tenant, request id or positive deadline (no query ran) |
| `B_INVALID_REQUEST` | facade | no | `k` out of 1..200, unknown filter key, bad ids or lookup items, non-canonical principals |
| `B_TIMEOUT` | facade | yes | `deadline_ms` exceeded |
| `B_BACKEND_UNAVAILABLE` | facade | yes | database down, or the HNSW index is missing or still building (keyword search still works), or the facade is not ready; not retryable for an internal error |
| `B_EMBEDDING_VERSION_MISMATCH` | facade | yes | query vector from another model or dimension: embed again, or use `vector_search_text` |

## Observability

- **Spans** (OpenTelemetry API; no-ops until an SDK is installed, `telemetry.setup_tracing()` prints
  them): `b.ingest` with children `b.ingest.M1_enrich` ... `M5_activate` (attributes `b.request_id` =
  A's `ingestion_id`, `b.trace_id` = A's `trace_id`), and `b.facade.<op>` for every facade call
  (`b.request_id`, `b.trace_id`, `b.tenant_id`, `b.returned`, `b.acl_dropped`).
- **Logs**: one JSON line per facade call and per ingest on logger `component_b.calls`:
  `ts, component, op, request_id, trace_id, tenant_id, k, returned, acl_dropped, embedding_version,
  took_ms, status` (+ `error_code`). Never chunk text or query text. ACL re-check drops are logged on
  `component_b.security` as `SECURITY ALERT` and must be 0.
- **Audit**: every facade call appends a row to `search_audit` (the only place query text is kept;
  `b_auditor` reads it, the facade role can only insert). A failed audit write is logged and never
  fails the search.

## Layout

| Path | Contents |
| --- | --- |
| `contracts/` | Pydantic models; JSON Schemas are exported to `/contracts/schemas/` |
| `adapters/component_a.py` | A's record + manifest -> B's input (the only place A's schema is read) |
| `metadata/` `chunker/` `embedder/` | M1, M2, M3 (pure functions, no database) |
| `store/` | migrations, `write_staging`, `ingest`, Postgres embedding cache |
| `lifecycle/` | state machine, `activate`, `delete`, `purge_deleted`, `update_acl`, `reconcile` |
| `facade/` | the only read path |
| `telemetry.py` | spans and JSON log lines |
| `/eval`, `/scripts/reembed.py` | retrieval eval, model-upgrade dry run |
