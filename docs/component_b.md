# Component B architecture: metadata, chunking, embeddings and indexing

Dec 17, 2026 @Student

## 1. Purpose and scope 🎯

Component B turns clean documents from Component A into a **searchable, versioned, permission-aware knowledge base** that Component C can query safely. It uses **zero LLM calls**. The only ML model in B is the embedding model, because nothing deterministic can measure meaning.

### Force me to get it first 🧠

Before reading on, answer these in your head:

- If you cut a policy into small pieces, how will a later answer still say **“HR Policy, page 4, section 4.2”**?
- If HR uploads a new version of the leave policy, how do you stop the old “20 days” chunk from being searched as if it is still true?
- If an engineer searches, how do you make sure a salary chunk is **never even fetched**, not just hidden later?

Every module below exists to answer one of these.

### Real-life example 📚

Component B is the **library cataloguing team**:

- **Metadata** = the label on each book: subject, edition, who may borrow it.
- **Chunking** = cutting each book into index cards, each card saying which book, page and chapter it came from.
- **Embeddings** = a “meaning fingerprint” on each card so cards about the same idea sit near each other.
- **Hybrid index** = two catalogues: one by meaning, one by exact words.
- **Search facade** = the only window visitors can ask at. It checks your ID before it opens any drawer.

### The team lead’s rule, applied to B

> Most operations should be deterministic, measurable and independently testable. Use ML only where it gives a clear advantage.

For B this means:

- Same input + same config = **same chunks, same IDs, same index**, every time.
- Every module is a plain function with typed input and output, tested alone.
- ML is used in exactly **one** place (embeddings), and that model is pinned, versioned and cached.
- No LLM decides a chunk boundary, a document type, a trust level or a permission.

### In scope

- Blocks 7 to 11 of the architecture: metadata enrichment, structure-aware chunking, embedding generation, hybrid index construction, searchable knowledge base.
- Document lifecycle inside the index: new version, delete, permission change, re-embedding.
- The search interface that Component C calls.

### Out of scope

- Parsing, OCR, PII redaction (Component A).
- Query understanding, RRF fusion, retrieval planning (Component C).
- Reranking, contradiction detection, sufficiency (Component D).
- User login and identity issuance (platform). B only **receives** a trusted identity and enforces it.

## 2. Where B sits in the system 🗺️

B owns architecture blocks 7 to 11 and is the second link in the A → B → C → D → E chain. It runs **offline** when documents arrive, and its search API runs **online** for every question.

*Diagram: B turns clean documents from A into the only search door for C (component chain A to E, with B's five blocks)*

Inside B: architecture blocks 7 to 11 · In: NormalizedDocument + manifest from A. Out: permission-filtered search API for C and D.\
zoom in\
A Ingestion · Parse, OCR, · redact\
B Indexing · Chunk, embed, · index, search\
C Retrieval · Understand, · hybrid + RRF\
D Evidence · Rerank, check · sufficiency\
E Harness · Generate, · verify, answer\
7 Metadata · type, trust, · access list\
8 Chunking · parent-child, · page refs\
9 Embeddings · batch, cache, · versioned\
10 Index · vector + BM25, · permissions\
11 Search API · filtered, · versioned

Everything upstream of B (parsing, OCR, redaction) is A’s job. Everything after the search call (fusion, reranking, answering) belongs to C, D and E. B’s two outputs are the knowledge base itself and the search door into it.

## 3. Internal architecture 🏗️

B is five offline modules that write into one Postgres database, plus one online facade (M6) that is the only way to read from it.

*Diagram: Five modules write one Postgres store; one facade is the only way in (Component B internal architecture · 6 modules, 4 tables)*

OFFLINE: runs when a document arrives from A\
ONLINE: runs for every question\
Postgres: one database, one transaction per document version\
cache\
writes\
swaps\
context\
calls\
filtered SELECT\
M1 Metadata · checks manifest, · no ACL = stop\
M2 Chunker · sections, rows, · stable IDs\
M3 Embedder · cache, batch, · pinned model\
M4 Writer · one transaction, · as STAGING\
M5 Lifecycle · activate, swap, · delete, ACL\
documents · one row per version, · state, ACL, trust\
parent\_chunks · one row per section, · for fuller context\
chunks · text + vector (HNSW) · + BM25 + ACL array\
embedding\_cache · hash(model + text) · to stored vector\
API gateway · verified token gives · tenant + principals\
M6 Search facade · adds tenant + ACL filters, · re-checks every row\
Component C · embed\_query, vector and · keyword search, then RRF

Read it top to bottom: documents flow left to right through M1 to M5 and land in Postgres. M3 reads and fills the embedding cache. M4 writes everything for a version in one transaction, and M5 makes it live. At query time, the gateway’s verified identity goes into M6, which adds the permission filters itself before any row is read. Section 4 explains each box line by line.

## 4. The six submodules, line by line 🧩

B is six small modules in a row. Each one takes a typed object in and gives a typed object out, so each can be tested alone with fixtures.

```
NormalizedDocument (from A)
   ↓  M1 Metadata Enricher & Validator
EnrichedDocument
   ↓  M2 Structure-Aware Chunker
list[ParentChunk] + list[ChildChunk]
   ↓  M3 Embedding Batcher & Cache
list[EmbeddedChunk]
   ↓  M4 Index Writer (vector + BM25, one transaction)
chunks in status STAGING
   ↓  M5 Version / Re-Index Manager (atomic activate)
chunks in status ACTIVE
   ↓  M6 Permission-Aware Search Facade  ← Component C calls this
```

### M1. Metadata Enricher & Validator 🏷️

**Job:** attach the labels every later step depends on, and refuse documents whose labels are missing.

**Real-life example:** a courier will not ship a parcel with no address. M1 will not index a document with no access list.

**Where metadata comes from (no guessing):**

- From A’s `NormalizedDocument`: `document_id`, `document_version`, `content_hash`, pages, sections, provenance.
- From the **ingestion manifest** that the uploader or admin fills in: `tenant_id`, `doc_type`, `owner_department`, `access_control`, `trust_level`, `effective_date`, `supersedes`.
- Derived by rules: `title` (first level-1 heading, else file name), `page_count`, `section_count`.

**Rules, in order:**

1. Validate the input against the A to B schema (Pydantic). Bad schema = reject with `B_INPUT_INVALID`.
2. If `processing_status` from A is not `completed`, stop. Never index a half-extracted document.
3. `access_control` must be present and non-empty. Missing = `QUARANTINED` with `B_ACL_MISSING`. **Deny by default.**
4. `trust_level` must be one of `approved | draft | external | archived`. Unknown value = reject.
5. `doc_type` comes from the manifest. If absent, a rule table maps upload folder to type (`/hr/policies/*` = `policy`). Still absent = `unknown`, which is allowed but flagged.
6. `effective_date` missing = allowed, but flagged, because D needs it to settle version conflicts.

**Why no ML here:** document type, trust and permissions are business decisions. A classifier that is 95% right would put 1 in 20 confidential files in the wrong bucket. Rules are 100% predictable and auditable.

```python
def enrich(doc: NormalizedDocument, manifest: IngestionManifest) -> EnrichedDocument:
    if doc.processing_status != "completed":
        raise BError("B_UPSTREAM_INCOMPLETE", retryable=False)
    if not manifest.access_control:
        raise BError("B_ACL_MISSING", retryable=False, quarantine=True)
    doc_type = manifest.doc_type or FOLDER_RULES.match(manifest.source_path) or "unknown"
    return EnrichedDocument(
        **doc.dict(),
        tenant_id=manifest.tenant_id,
        doc_type=doc_type,
        trust_level=TrustLevel(manifest.trust_level),
        access_control=sorted(set(manifest.access_control)),
        effective_date=manifest.effective_date,
        title=first_h1(doc) or manifest.filename,
    )
```

### M2. Structure-Aware Chunker ✂️

**Job:** cut each document into small pieces that keep their meaning **and** their address (doc, page, section).

**Real-life example:** cutting a textbook into flashcards, where every card has “Chapter 4.2, page 37” written in the corner.

**Two levels (parent-child):**

- **Parent chunk** = one section (for example “4.2 Annual Leave”). Max about 1,200 tokens. Used by D to give the LLM fuller context.
- **Child chunk** = a small piece inside the parent, target about 256 tokens, max 400. This is what gets embedded and searched, because small pieces match questions more precisely.

Search on the small card, read the whole section. That is the parent-child idea.

**Split order (try the biggest natural break first):**

1. Section boundaries (headings from A).
2. Paragraph boundaries.
3. Sentence boundaries (rule-based sentence splitter).
4. Token window, only if one sentence alone is longer than the max.

**Overlap:** the last sentence of child N is repeated at the start of child N+1 (about 30 to 50 tokens), so a fact on a boundary is never lost.

**Special content:**

- **Tables:** one chunk per group of rows (for example 10 rows), with the **header row repeated** in every chunk. A row is never split. The table caption goes in the context header.
- **Lists:** a list stays with the sentence that introduces it (“You must submit:”).
- **Tiny sections** (under about 40 tokens): merged with the next sibling section, keeping both section paths.

**Context header (cheap, big win):** each child stores a breadcrumb like `HR Policy v3 > 4 Leave > 4.2 Annual Leave`. The embedding and BM25 text = header + chunk text. The **citation text** stays the raw chunk text only. This helps a chunk like “24 days per year” match “annual leave”, because the heading words travel with it.

**Provenance on every child:** `page_start`, `page_end`, `char_start`, `char_end` (offsets in A’s page text; `null` on table chunks, whose text B renders, see section 25), `section_path`, `ordinal`.

**Deterministic IDs:**

```python
chunk_id = sha256(f"{document_id}|{version}|{'/'.join(section_path)}|{ordinal}|{CHUNKER_VERSION}")[
    :20
]
parent_id = sha256(f"{document_id}|{version}|{'/'.join(section_path)}|parent|{CHUNKER_VERSION}")[
    :20
]
text_hash = sha256(normalize(text))
```

Same document + same chunker version = same IDs. So re-running ingestion does nothing new (**idempotent**). Changing chunker settings bumps `CHUNKER_VERSION`, which creates new IDs on purpose.

**Token counting:** use the **embedding model’s own tokenizer**, so “400 tokens” means the same thing the model sees.

**Invariants (each one is a test):**

- No empty chunk. No child above the max tokens.
- Every child has a `page_start` and a `parent_id` that exists.
- Children of a parent, in order, cover the parent’s text (allowing for overlap).
- `doc.pages[p].text[char_start:char_end]` gives back exactly the chunk text. This is what makes citations provable for text chunks; every chunk also has a `ChunkOrigin` (section 25).

### M3. Embedding Batcher & Cache 🔢

**Job:** turn each child chunk into a vector, fast and repeatably. **This is the one place ML earns its spot:** no rule can tell that “vacation days” and “annual leave” mean the same thing.

**Model pinning:** the model name and its exact revision are pinned in config. That makes an `embedding_version` string like `bge-small-en-v1.5@<revision>|norm=l2|prefix=v1`. Every vector is stored with it.

**Cache:** before calling the model, look up `cache_key = sha256(embedding_version + embed_text)`. Hit = reuse the stored vector. Re-uploading an unchanged document costs **zero** model calls.

**Batching:** sort pending texts by length, then send batches of 32 to 64 (tune on your hardware). Similar lengths mean less padding, so faster.

**Normalize:** L2-normalize every vector. Then cosine similarity = dot product, which is what the index uses.

**Query side belongs to B too:** B exposes `embed_query(text)`. Component C must call this, never its own model. Many embedding models expect different prefixes for queries and passages. If C embedded queries with another model or prefix, search would silently get worse. One owner for both sides removes that risk.

**Failures:** model error or timeout = retry up to 3 times with backoff. Still failing = document goes to `EMBED_FAILED`, is **not** activated, and an alert is logged.

```python
def embed_chunks(chunks: list[ChildChunk]) -> list[EmbeddedChunk]:
    keys = [sha256(EMB_VERSION + c.embed_text) for c in chunks]
    cached = cache.get_many(keys)
    todo = [c for c, k in zip(chunks, keys) if k not in cached]
    for batch in batched(sorted(todo, key=lambda c: len(c.embed_text)), BATCH_SIZE):
        vecs = retry(
            lambda: model.encode([c.embed_text for c in batch], normalize_embeddings=True), tries=3
        )
        cache.put_many({sha256(EMB_VERSION + c.embed_text): v for c, v in zip(batch, vecs)})
    return [
        EmbeddedChunk(**c.dict(), vector=cache.get(k), embedding_version=EMB_VERSION)
        for c, k in zip(chunks, keys)
    ]
```

### M4. Index Writer (vector + BM25) 🗂️

**Job:** store every chunk so it can be found two ways: by meaning (vector) and by exact words (BM25).

**Why both:** vector search finds “vacation” when the doc says “leave”. BM25 finds “Form RB-12” or “Section 7.3” exactly, where vectors are weak. C fuses the two lists.

**Recommended layout:** one Postgres database holds the chunk row, its vector column (pgvector, HNSW index) and its BM25 index (see section 11 for options). Because all three live in **one row in one database**, a single transaction writes them together. The vector index and keyword index can never disagree.

**Write rule:** all chunks of one document version are written in **one transaction**, in status `STAGING`. Staging chunks are invisible to search. If anything fails mid-way, the transaction rolls back and nothing half-written exists.

**Idempotent upsert:** `INSERT ... ON CONFLICT (chunk_id) DO NOTHING`. Running the same job twice is safe.

### M5. Version / Re-Index Manager 🔁

**Job:** own the life of each document in the index: new version, delete, permission change, model upgrade. It is a small **state machine** (drawn in section 9).

**Activate a new version (atomic swap):** in one transaction, set the new version’s chunks to `ACTIVE` with `is_latest = true`, and the old version’s to `SUPERSEDED` with `is_latest = false`. A search either sees the old version or the new one, never both and never neither.

**Old versions are kept, not deleted.** Default search returns only the latest. With `include_superseded=true`, C or D can still see old versions, which D needs to explain “the policy changed from 20 to 24 days”.

**Delete:** set status `DELETED` in the same transaction as the request, so it disappears from search at once. A purge job removes rows later.

**Permission change:** update the ACL on the document row **and** every chunk row in one transaction, and bump `acl_version`. No re-chunking or re-embedding needed.

**Model upgrade (blue-green re-embedding):**

1. Add a new vector column (or table) for `embedding_version` v2.
2. Backfill in the background. The cache avoids duplicate work.
3. Build the new HNSW index.
4. Run the golden retrieval eval on v1 vs v2.
5. If v2 wins, flip `active_embedding_version` in config. Keep v1 for rollback.

**Concurrency:** take a per-document lock (Postgres advisory lock on `hash(document_id)`) so two uploads of the same document cannot race.

**Reconciliation job (nightly):** for each active document, check that chunk counts, vectors and BM25 entries match what was written. Mismatch = alert.

### M6. Permission-Aware Search Facade 🔐

**Job:** the **only** read path into the knowledge base. Component C never writes SQL against B’s tables.

**Real-life example:** a bank teller. You can’t walk into the vault. You hand your ID to the teller, who fetches only what your account allows.

**Every call needs a `SearchContext`** built from the trusted identity: `tenant_id`, `principals` (user id + roles + department groups), `request_id`, `deadline_ms`. No context = error, and no query runs.

**The facade always adds these filters itself:** C cannot turn them off.

```sql
WHERE tenant_id = :tenant
  AND access_control && :principals        -- array overlap: any of my groups is allowed
  AND status = 'ACTIVE'
  AND (is_latest OR :include_superseded)
  AND embedding_version = :active_version
```

**Filter inside the search, not after:** restricted chunks are never read into memory, so they can never leak.

**Second check (defense in depth):** before returning, the facade re-checks each row’s ACL in Python. A row that fails = dropped + security alert. This should never fire. If it does, there is a bug.

**Known trap with filtered vector search:** an HNSW index finds nearest neighbours first, then the filter removes some, so you may get fewer than `k` results. Fix by using pgvector’s iterative index scans or raising `ef_search`, and test that `k` results come back for a heavily restricted user.

**What it returns:** raw ranked lists with scores and full provenance. It does **not** fuse lists. RRF fusion belongs to C.

## 5. Deterministic vs ML: every decision in B ⚖️

Out of 12 decisions in B, **11 are deterministic** and **1 uses ML** (embeddings). **0 use an LLM.** The test for ML: is there a clear, measurable gain that rules cannot get?

| Decision | Method | Why this choice | How we test it |
| --- | --- | --- | --- |
| Validate input schema | Pydantic schema | Exact pass or fail | Fixtures with missing / wrong fields |
| Document type | Manifest field, then folder rule table | Business label, must be auditable | Rule table unit tests |
| Trust level | Manifest enum | Set by the document owner, not guessed | Reject unknown values |
| Access control | Manifest list, deny by default | A wrong guess is a data leak | Missing ACL goes to quarantine |
| Section tree | Headings from A | A already found structure | Golden documents |
| Chunk boundaries | Section, paragraph, sentence rules + token limits | Same input gives same chunks | Invariant and boundary tests |
| Table chunks | Row groups + repeated header | Never split a row | Table fixtures |
| Chunk and parent IDs | SHA-256 of stable fields | Idempotent re-runs | Run twice, compare IDs |
| Duplicate chunks | Text hash | Exact and cheap | Duplicate fixtures |
| **Text to vector** | **Embedding model (ML)** | **Only way to capture meaning and synonyms** | **Recall@k on golden queries** |
| Keyword index | BM25 (a formula, not ML) | Exact words, codes, IDs | Known-term queries |
| Version swap, delete, ACL change | Transactions + state machine | Must be all-or-nothing | State transition tests |

One optional ML candidate, **not** in the first build: language detection, only if the company has documents in more than one language. Add it only if the golden set shows a need.

## 6. Input contract, output contract and storage 📜

B takes A’s `NormalizedDocument` plus an `IngestionManifest`, and produces `ChunkRecord` rows in four tables. Field names below are a proposal to finalize with A, C, D and Role 6.

### 6.1 Input: what B needs from A

A’s draft contract already has `document_id`, `document_version`, `content_hash`, `pages[]`, `provenance`, `processing_status`, `warnings[]`. **B needs three additions from A:**

- `sections[]` as a list with `level`, `title`, `page`, `char_start` (not just a list of names), so B can build the section tree.
- `tables[]` with `page`, `header_row`, `rows[]`, `caption`, so B can chunk tables by row.
- Stable `char` offsets in each page’s text, so citations can point to an exact span.

### 6.2 Input: the ingestion manifest

```json
{
  "document_id": "DOC001",
  "tenant_id": "acme",
  "source_path": "/hr/policies/leave_policy_v3.pdf",
  "doc_type": "policy",
  "owner_department": "HR",
  "access_control": ["group:all_employees"],
  "trust_level": "approved",
  "effective_date": "2026-01-01",
  "supersedes": "v2"
}
```

Open question for the team: who fills this in? An admin upload form is the simplest answer.

### 6.3 Output: ChunkRecord (what C and D receive)

```json
{
  "chunk_id": "c_9f2a1b7e44d0a6c3e1f8",
  "parent_id": "p_41ab09c2d7e5f6a8b3c1",
  "document_id": "DOC001",
  "document_version": "v3",
  "tenant_id": "acme",
  "text": "Employees are entitled to 24 days of annual leave per calendar year.",
  "context_header": "Leave Policy v3 > 4 Leave > 4.2 Annual Leave",
  "chunk_type": "text",
  "section_path": ["4 Leave", "4.2 Annual Leave"],
  "page_start": 4,
  "page_end": 4,
  "char_start": 1203,
  "char_end": 1270,
  "ordinal": 2,
  "token_count": 15,
  "text_hash": "sha256:...",
  "metadata": {
    "doc_type": "policy",
    "title": "Leave Policy",
    "trust_level": "approved",
    "effective_date": "2026-01-01",
    "owner_department": "HR",
    "access_control": ["group:all_employees"],
    "acl_version": 1
  },
  "status": "ACTIVE",
  "is_latest": true,
  "embedding_version": "bge-small-en-v1.5@<rev>|norm=l2|prefix=v1",
  "chunker_version": "chunker-1.1.0"
}
```

**Guarantees B makes on every ChunkRecord:**

- `chunk_id` and `parent_id` are stable across re-runs with the same versions.
- `page_start`, `section_path` and char offsets are always present. A citation can always be built.
- `metadata.access_control` is never empty.
- `status = ACTIVE` chunks of a document all have the same `document_version`, unless `include_superseded` was asked for.

### 6.4 Storage: four Postgres tables

| Table | One row per | Key columns |
| --- | --- | --- |
| `documents` | document version | `document_id`, `document_version`, `tenant_id`, `content_hash`, `state`, `is_latest`, `access_control[]`, `acl_version`, `trust_level`, `doc_type`, `effective_date`, `chunker_version`, `created_at` |
| `parent_chunks` | section | `parent_id`, `document_id`, `document_version`, `text`, `section_path[]`, `page_start`, `page_end` |
| `chunks` | child chunk | all ChunkRecord fields + `embedding vector(384)` + BM25 index on `context_header \|\| text` |
| `embedding_cache` | unique text per model | `cache_key`, `embedding_version`, `vector`, `created_at` |

Indexes on `chunks`: HNSW on `embedding` (cosine), BM25 on text, GIN on `access_control`, B-tree on `(tenant_id, status, is_latest)`.

The ACL is copied onto every chunk row on purpose (denormalized). The search filter then needs no join, and M5 keeps the copies in sync inside one transaction.

## 7. Search API contract for Component C 🔌

The facade's public functions (versioned contract: section 26). Every one requires a trusted `SearchContext`, and every one applies the permission filter inside the query. C fuses results with RRF; B does not.

| Function | What it does | Used by |
| --- | --- | --- |
| `embed_query_versioned(text)` | The question's vector (**same** model and prefix as the chunks) with its `embedding_version` (section 27) | C |
| `embed_query(text)` | The vector only; kept for existing callers | C |
| `vector_search_text(ctx, query_text, k, filters)` | Embeds and searches under one reading of the active version | C |
| `vector_search(ctx, query_vector, k, filters)` | Top-k chunks by cosine similarity | C |
| `keyword_search(ctx, query_text, k, filters)` | Top-k chunks by BM25 | C |
| `get_chunks(ctx, chunk_ids)` | Fetch chunks by ID (still permission-checked) | C, D |
| `get_parent(ctx, chunk_id)` | Fetch the parent section of a chunk | D |
| `get_origins(ctx, chunk_ids)` | Source map of each chunk (section 25) | D, E |
| `get_neighbors(ctx, chunk_id, before, after)` | Fetch the chunks just before and after | D |
| `lookup_by_revision(ctx, items)` | Record + source map of exact revisions | Platform registry (for D, E) |
| `health()` | Readiness, index status, active embedding version, counts | Ops |
| `check_ready()` | Whether the database may be searched, with reasons (section 29) | Startup, ops |

### Request

```json
{
  "context": {
    "tenant_id": "acme",
    "principals": ["user:ravi", "role:engineer", "group:engineering", "group:all_employees"],
    "request_id": "REQ-7f3a",
    "deadline_ms": 400
  },
  "query_text": "annual leave entitlement",
  "k": 30,
  "filters": {
    "doc_type": ["policy"],
    "trust_level": ["approved"],
    "effective_on": "2026-12-17",
    "include_superseded": false
  }
}
```

`principals` must come from the API gateway’s verified token, **never** from the user’s message. Optional `filters` can only **narrow** results. No filter can widen access.

### Response

```json
{
  "schema_version": "component-b.search.v1",
  "request_id": "REQ-7f3a",
  "search_type": "keyword",
  "index_version": "bge-small-en-v1.5@<rev>|bm25-v1|gen:5f0c1d2e3a4b5c6d",
  "embedding_version": "bge-small-en-v1.5@<rev>",
  "results": [
    { "rank": 1, "score": 12.84, "chunk": { "...": "full ChunkRecord, without the vector" } }
  ],
  "returned": 1,
  "filtered_out_by_acl": null,
  "took_ms": 23,
  "status": "ok"
}
```

- An empty result is `status: ok` with `results: []`. **Never** an error, and never padded with weak matches.
- `filtered_out_by_acl` is always `null` to the caller. Saying “3 results were hidden” would itself leak that secret documents exist. The real count goes only to the audit log.
- Scores from vector and keyword search are on different scales. C must fuse by **rank** (RRF), not by adding scores.

### Latency budget (starting targets, to confirm with Role 7)

- `vector_search` and `keyword_search`: p95 under 150 ms each at k = 30 for up to 100k chunks.
- `embed_query`: p95 under 50 ms on CPU for a small model.
- If `deadline_ms` will be missed, return `B_TIMEOUT` instead of a late answer.

## 8. Error contract and failure behavior 🚨

B’s one rule: **a document is either fully searchable or not searchable at all.** There is no half-indexed state that search can see, and no error is ever swallowed silently.

### Error shape

```json
{
  "error_code": "B_ACL_MISSING",
  "message": "Document DOC001 v3 has no access_control in its manifest.",
  "retryable": false,
  "document_id": "DOC001",
  "document_version": "v3",
  "stage": "M1_metadata",
  "request_id": "ING-55c1",
  "resulting_state": "QUARANTINED"
}
```

### Ingestion errors (offline)

| Code | When | Retryable | What B does |
| --- | --- | --- | --- |
| `B_INPUT_INVALID` | A’s record fails the schema | No | Reject, report to A |
| `B_UPSTREAM_INCOMPLETE` | A’s status is not `completed` | No | Reject, report to A |
| `B_ACL_MISSING` | No access list | No | Quarantine, alert admin |
| `B_METADATA_INVALID` | Unknown trust level, bad date | No | Quarantine, alert admin |
| `B_CHUNK_INVARIANT` | A chunk breaks an invariant (empty, too long, no page) | No | Fail document, alert B owner (it is a bug) |
| `B_SOURCE_MAP_AMBIGUOUS` | A chunk cannot be mapped to exactly one source (section 25) | No | Document `INDEX_FAILED`, nothing activated; fix A's record |
| `B_EMBED_FAILED` | Model error or timeout after 3 retries | Yes | Document stays `EMBED_FAILED`, retried by the job runner |
| `B_INDEX_WRITE_FAILED` | Database write fails | Yes | Transaction rolls back, retried |
| `B_VERSION_CONFLICT` | Same version uploaded twice with different content hash | No | Reject, alert admin |
| `B_DUPLICATE_VERSION` | Same version, same hash | Not an error | No-op, return existing state |

### Search errors (online)

| Code | When | Retryable | What C should do |
| --- | --- | --- | --- |
| `B_CONTEXT_REQUIRED` | No `SearchContext`, or no tenant, request id or positive deadline | No | Fail the request. Never retry without identity |
| `B_INVALID_REQUEST` | `k` out of range, unknown filter, empty or non-canonical principals | No | Fix the call |
| `B_TIMEOUT` | Deadline would be missed | Yes, within C’s retry budget | Retry once or continue with the other search type |
| `B_BACKEND_UNAVAILABLE` | Database down | Yes | Retry with backoff, then report to E |
| `B_EMBEDDING_VERSION_MISMATCH` | Query vector made with a different model version | Yes, after re-embedding | Call `embed_query_versioned` again, or use `vector_search_text` |

**Partial results:** if keyword search works but vector search times out, C still gets the keyword list and can decide. B never returns a mixed or guessed result to hide a failure.

## 9. Data flow: the five things that happen to a document 🔄

Every change to the index is one of five flows, and each ends in a single transaction, so search never sees a half-done state.

### 9.1 New document

1. Job runner receives `NormalizedDocument` + manifest. Takes the per-document lock.
2. M1 validates and enriches. Missing ACL ends here in `QUARANTINED`.
3. M2 builds the section tree, parents, children, IDs. Invariant check.
4. M3 embeds children (cache first, model for the rest).
5. M4 writes document row, parents, children in **one transaction** as `STAGING`.
6. M5 runs post-write checks (row counts, vectors present), then flips to `ACTIVE` + `is_latest` in one transaction.
7. Log: chunk count, cache hit rate, time per stage.

### 9.2 New version of an existing document

Same as 9.1 up to step 5. Then in **one transaction**: new version `ACTIVE`, `is_latest = true`; old version `SUPERSEDED`, `is_latest = false`. Unchanged paragraphs hit the embedding cache, so a small edit costs only a few model calls.

### 9.3 Delete

1. Request arrives with `document_id` (all versions or one).
2. One transaction sets `DELETED` on the document and its chunks. Gone from search at once.
3. Nightly purge job removes rows older than the retention period (team to decide, for example 30 days).

### 9.4 Permission change

One transaction updates `access_control` and bumps `acl_version` on the document row and every chunk row. No re-chunking, no re-embedding. Test: a user removed from a group stops seeing the chunks on the very next search.

### 9.5 Embedding model upgrade

1. Add v2 vector column. Backfill in the background (old v1 keeps serving).
2. Build v2 HNSW index.
3. Run golden retrieval eval on v1 and v2.
4. If v2 is better, flip `active_embedding_version`. `embed_query` switches at the same moment.
5. Keep v1 for one release for rollback, then drop.

### Document states

- **Happy path:** `RECEIVED → ENRICHED → CHUNKED → EMBEDDED → STAGING → ACTIVE`
- **Later life:** `ACTIVE → SUPERSEDED` (new version) or `ACTIVE → DELETED`
- **Side exits:** `QUARANTINED` (bad metadata, needs a human), `EMBED_FAILED` / `INDEX_FAILED` (retryable, the runner tries again)
- Only `ACTIVE` (and `SUPERSEDED` when asked) is ever visible to search.

## 10. Security and permission design 🔒

B enforces access with five layers. If one layer has a bug, the next one still blocks the leak.

1. **Deny by default at ingestion.** No ACL = not indexed (`QUARANTINED`).
2. **Tenant isolation.** Every row has `tenant_id`; every query filters on it. Option for later: Postgres Row-Level Security so even a raw SQL bug cannot cross tenants.
3. **Filter inside the search.** The ACL and status filters are part of the SQL that runs the vector and BM25 search, so restricted chunks are never loaded.
4. **Facade is the only door.** C gets a client library, not database credentials. The DB role used by the facade can only `SELECT` from `chunks` and `parent_chunks`.
5. **Re-check before return.** The facade checks each returned row’s ACL again in code. A mismatch drops the row and raises a security alert.

### ACL model (proposal)

- `access_control` is a list of principal strings: `group:all_employees`, `dept:hr`, `role:finance_manager`, `user:ravi`.
- A user can read a chunk if **any** of their principals is in the chunk’s list (array overlap).
- Granularity is **per document** for v1. Per-section permissions are an open question (section 16).

### Things B must never do

- Trust roles or groups from the query text or request body. Only the gateway’s verified token counts.
- Tell the caller how many results were hidden by permissions.
- Store secrets or unredacted PII. B indexes only what A has already scanned and redacted; B checks A’s `security_status` field and refuses records that skipped scanning.
- Treat text inside a document as an instruction. B stores text as data only. (Indirect prompt injection is handled by rails later, but B can tag chunks that A flagged as suspicious, so D and E can treat them carefully.)

### Audit

Every search writes an audit row: `request_id`, principals, filters, returned chunk IDs, count dropped by ACL. Every ingestion writes: who uploaded, ACL applied, state changes.

## 11. Tech stack recommendation 🧰

Recommended: **Python + Pydantic, Postgres with pgvector for vectors and a BM25 extension for keywords, a small bge-family embedding model, and a custom chunker.** One database means one transaction covers chunk, vector and keyword entry together, which removes a whole class of sync bugs. All choices are candidates until Role 8 and the team approve them.

### Recommended stack

| Need | Pick | Why |
| --- | --- | --- |
| Language and schemas | Python 3.11+, Pydantic v2 | Typed contracts, same as the rest of the team |
| Chunker | Custom, rule-based | Needs parent-child, tables, char offsets and stable IDs. Generic splitters give none of these out of the box |
| Tokenizer | The embedding model’s Hugging Face tokenizer | Token counts match what the model sees |
| Embedding model | `bge-small-en-v1.5` (384 dims) to start, `bge-base-en-v1.5` (768) as the upgrade test | Small runs fine on CPU. Upgrade only if the golden eval shows a recall gain |
| Embedding runtime | `sentence-transformers` | Simple batching, normalization built in |
| Database | Postgres | Transactions, JSONB metadata, arrays for ACL, team already knows it |
| Vector index | pgvector, HNSW, cosine | Lives in the same row and transaction as the chunk |
| BM25 | ParadeDB `pg_search` extension (true BM25 inside Postgres) | Keeps everything in one transaction. Fallback: Postgres full-text search for the prototype only, since its ranking is not BM25 |
| Embedding cache | Postgres table (Redis optional later) | Durable, no extra service at first |
| Job runner | Postgres job table with `SELECT ... FOR UPDATE SKIP LOCKED`, or RQ/Celery on Redis | Retries and one-worker-per-document without a heavy queue |
| Tests | pytest, Hypothesis (property tests), testcontainers for a real Postgres | Invariants and isolation tested on the real database |
| Telemetry | OpenTelemetry + structured JSON logs | Matches the team’s observability plan |

### Alternatives considered

| Option | Good at | Why not first choice for B |
| --- | --- | --- |
| Qdrant | Fast filtered vector search, payload filters, sparse vectors for hybrid | A second system next to Postgres metadata. Needs an outbox pattern to stay in sync |
| OpenSearch / Elasticsearch | Mature BM25, also has k-NN | Heavy to run for a student team; still separate from metadata store |
| FAISS | Very fast in-memory vector search | A library, not a database: no metadata filters, no transactions, no persistence by itself |
| Chroma | Easy to start | Weaker for strict multi-tenant permissions and transactional updates |
| `rank_bm25` (Python) | Zero setup | In-memory only. Fine for unit tests and the Phase 1 baseline, not for the real index |
| LangChain text splitters | Quick | No parent-child, no char offsets, no stable IDs, harder to make deterministic tests around |

**Decision trigger to revisit:** if the corpus grows past roughly a few million chunks, or filtered vector search p95 goes over budget, benchmark Qdrant against pgvector on our own data before switching.

## 12. Observability: what B logs and measures 📊

Every ingestion job and every search call emits a structured log line and a trace span carrying `request_id` and `trace_id`, so Role 7 can follow one document or one question across A to E.

### Ingestion metrics

| Metric | Why it matters |
| --- | --- |
| Documents by state (`ACTIVE`, `QUARANTINED`, `EMBED_FAILED`) | Spot stuck or rejected documents |
| Time per stage (M1 to M5) | Find the slow step |
| Chunks per document, tokens per chunk (histogram) | Catch chunker bugs, for example one 3,000-token chunk |
| Embedding cache hit rate | Should be high on re-uploads |
| Embedding throughput (chunks per second) | Capacity planning |
| Reconciliation mismatches | Must be 0 |

### Search metrics

| Metric | Why it matters |
| --- | --- |
| p50 / p95 latency for `vector_search`, `keyword_search`, `embed_query` | Latency budget |
| Empty-result rate | Many empties can mean a chunking or embedding problem |
| Results returned vs `k` for restricted users | Detects the filtered-HNSW short-result trap |
| ACL re-check drops | Must be 0. Any non-zero value is a security bug |
| `B_CONTEXT_REQUIRED` count | Shows callers forgetting identity |

### Log line example

```json
{"ts": "2026-12-17T16:20:11Z", "component": "B", "op": "vector_search", "request_id": "REQ-7f3a", "trace_id": "TR-91c0", "tenant_id": "acme", "k": 30, "returned": 30, "acl_dropped": 0, "embedding_version": "bge-small-en-v1.5@<rev>", "took_ms": 41, "status": "ok"}
```

No chunk text and no query text in normal logs (they may hold sensitive content). Query text goes only to the access-controlled audit table.

## 13. Testing strategy 🧪

Because B is deterministic, almost all of it can be tested with exact expected outputs. Only the embedding step is judged by a score (recall), and that score is what tunes chunk size.

### Unit tests (per module, no database)

- **M1:** each rule, each rejection code, folder-to-type table.
- **M2:** golden documents (a policy with headings, a table-heavy PDF, a one-paragraph TXT, a CSV) with expected chunk lists checked in. Any chunker change shows up as a diff.
- **M2 property tests (Hypothesis):** random documents must always satisfy the invariants: no empty chunk, no chunk over max tokens, every chunk has a page, char offsets give back the exact text, children cover the parent.
- **M3:** cache hit skips the model (mock model counts calls); same text gives same vector (cosine over 0.9999); version string changes the cache key.

### Integration tests (real Postgres via testcontainers)

- **Idempotency:** ingest the same document twice. Row counts and IDs do not change.
- **Atomic version swap:** while v2 activates, a loop of searches never sees both versions or neither.
- **Rollback:** force a failure halfway through the write. Zero rows of that version exist after.
- **Delete:** deleted document is gone from the next search.

### Security tests (negative tests, must all pass)

- Engineer principals search for words only in an HR-only document. **Zero results**, for both vector and keyword search.
- Tenant A searches for words only in tenant B’s document. Zero results.
- Missing `SearchContext` returns `B_CONTEXT_REQUIRED` and runs no query.
- `filters` trying to widen access (for example passing `access_control`) are rejected.
- ACL change: remove a group, next search hides the chunks.
- Heavily restricted user still gets `k` results when `k` allowed chunks exist (filtered-HNSW trap).

### Contract tests

- A to B: A’s real output fixtures validate against B’s input schema.
- B to C: C’s client calls the facade with recorded requests; responses validate against the agreed JSON schema.
- Schemas live in one shared package owned by Role 6, versioned.

### Retrieval quality eval (with Role 7)

- A golden set of about 50 to 100 questions, each labelled with the chunk(s) that answer it.
- Measure **Recall@5, Recall@20, MRR** for vector only, BM25 only.
- Use it to choose chunk size (for example 128 vs 256 vs 384 tokens), overlap, context header on or off, and embedding model. **Every tuning choice in B is decided by this number, not by opinion.**

## 14. Edge cases 🧱

Each row below becomes at least one test fixture.

| Edge case | What B does |
| --- | --- |
| Document with no headings at all | One synthetic parent per page; children by paragraph |
| One sentence longer than the max chunk size | Token-window split with overlap, flagged `split_reason: long_sentence` |
| Section shorter than about 40 tokens | Merged with the next sibling; both section paths kept |
| Table with 500 rows | Row groups of 10 with the header repeated; caption in context header |
| Table that spans two pages | One table, `page_start` and `page_end` differ; rows never split |
| Chunk spanning a page break | `page_start` and `page_end` both stored; citation shows “pp. 4 to 5” |
| Empty page or image-only page with failed OCR | Skipped, A’s warning copied to the document’s warnings |
| Same paragraph repeated in a document (headers, disclaimers) | Indexed once per section path; exact duplicates inside one section dropped with `duplicate_of` |
| Same file uploaded again unchanged | `B_DUPLICATE_VERSION`, no-op |
| Same version label, different content | `B_VERSION_CONFLICT`, rejected |
| Two versions uploaded at the same moment | Per-document lock; second waits, then becomes latest by `effective_date`, ties broken by upload time |
| New version has an older `effective_date` than the active one | Stored but **not** made latest; flagged for admin review |
| ACL list contains an unknown group name | Accepted (groups may be created later), but logged as a warning |
| CSV with thousands of rows | Treated like a table: row groups with header |
| Non-English text with an English-only model | Indexed, but flagged; recall check on a few samples before trusting it |
| Search with `k` larger than allowed chunks | Return what exists, never pad |
| Database reachable but HNSW index still building | `health()` reports `degraded`; vector search returns `B_BACKEND_UNAVAILABLE`, keyword search still works |

## 15. Milestones and effort 🗺️

About **18 to 23 working days** for one person, in six milestones. Each milestone ends with tests passing, so C can integrate early against a working facade instead of waiting for the full component.

1. **M0: Contracts and mocks (2 days, sprint days 1 to 2).** Pydantic schemas for input, ChunkRecord, search request and response, errors. A mock `NormalizedDocument` fixture set. A fake facade returning fixed results so C can start.
2. **M1: Metadata and chunker (4 to 5 days).** M1 and M2 with golden documents and property tests. Hardest part: tables and char offsets.
3. **M2: Embeddings and cache (2 to 3 days).** Model pinning, batching, cache table, `embed_query`.
4. **M3: Index and search facade (4 to 5 days).** Postgres schema, pgvector HNSW, BM25 index, transactional writer, facade with permission filter. **First real integration with C here.**
5. **M4: Lifecycle (3 to 4 days).** Version swap, delete, ACL change, job runner with retries, reconciliation job.
6. **M5: Hardening and eval (3 to 4 days).** Security negative tests, telemetry, golden retrieval eval, chunk-size tuning, re-embedding dry run, docs.

The first useful thing for the team lands at the end of M3: a real, permission-filtered search C can call. Everything after makes it safe to keep running.

## 16. Risks and open questions ❓

The biggest risk is not code: it is **who sets the access list and trust level for each document**. Without an answer, B correctly quarantines everything.

### Risks

| Risk | Effect | Mitigation |
| --- | --- | --- |
| Manifests arrive without ACLs | Nothing gets indexed | Admin upload form with required ACL field; demo dataset ships with manifests |
| Chunk size chosen by guess | Poor recall, D gets weak evidence | Decide by golden eval Recall@k, not opinion |
| Filtered HNSW returns fewer than `k` | C sees too little evidence for restricted users | Iterative scans or higher `ef_search`; dedicated test |
| BM25 extension not available on the team’s Postgres host | No true BM25 | Prototype on Postgres full-text search or `rank_bm25`, keep the facade interface the same, swap later |
| A’s section and table output is less structured than planned | Chunker falls back to paragraphs | Agree on 6.1 additions on sprint day 1; fallback path already designed |
| C embeds queries with its own model | Silent quality drop | `embed_query` owned by B; version check returns `B_EMBEDDING_VERSION_MISMATCH` |
| CPU-only machines make embedding slow | Long ingestion | Small model, cache, batching; GPU only if measured need |

### Open questions for the team (sprint day 1)

- [ ] Who fills in the ingestion manifest: an admin form, folder rules, or both? (A, B, Role 6)
- [ ] ACL granularity: per document only, or per section too? (B, Role 6)
- [ ] Principal naming scheme: `group:` / `dept:` / `role:` / `user:`? (Role 6, platform)
- [ ] Does A deliver `sections[]` with offsets and `tables[]` as in 6.1? (A, B)
- [ ] Should C call vector and keyword search separately (as proposed), or should B offer one `hybrid_search`? (B, C)
- [ ] Should D get superseded versions by default for conflict detection, or only on request? (B, D)
- [ ] Retention period for deleted and superseded documents? (Role 6)
- [ ] Postgres hosting: can we install pgvector and the BM25 extension there? (Role 9)
- [ ] Is any of the corpus non-English? Changes the embedding model choice. (Role 7)

## 17. Concepts to learn for Component B 🎓

Learn these in order. Each one maps to a module above.

### Level 1: needed for M1 and M2

- **Pydantic models and validation** (typed contracts, enums, validators)
- **Document structure:** headings, section trees, char offsets
- **Tokenization:** what a token is, why counts differ by model
- **Chunking strategies:** fixed-size, recursive, sentence-based, structure-aware, overlap
- **Parent-child (small-to-big) retrieval**
- **Hashing for stable IDs** (SHA-256), idempotency
- **Property-based testing** (Hypothesis)

### Level 2: needed for M3

- **Embeddings:** vectors, cosine similarity, dot product, L2 normalization
- **Bi-encoder models** (sentence-transformers), query vs passage prefixes
- **Embedding versioning and caching**
- **Batching and padding**

### Level 3: needed for M4 and M6

- **Approximate nearest neighbour (ANN)** search, **HNSW** (`m`, `ef_construction`, `ef_search`)
- **pgvector:** vector column, distance operators, index types
- **BM25:** term frequency, inverse document frequency, length normalization
- **Sparse vs dense retrieval**, why hybrid wins
- **Filtered vector search** and the post-filter short-result problem
- **Postgres:** transactions, `ON CONFLICT` upserts, GIN index on arrays, array overlap `&&`, JSONB

### Level 4: needed for M5 and security

- **State machines** for document lifecycle
- **Atomic swaps**, blue-green deployment
- **Advisory locks**, `SELECT ... FOR UPDATE SKIP LOCKED`
- **RBAC and ABAC**, deny by default, least privilege
- **Multi-tenancy** and Postgres **Row-Level Security**
- **Defense in depth**

### Level 5: needed for testing and eval

- **Recall@k, MRR, nDCG**
- **Golden datasets** for retrieval
- **Contract testing**, testcontainers
- **OpenTelemetry** spans and structured logging

### Check yourself ✅

1. Why does B store the **raw** chunk text for citations but embed **header + text**?
2. Two uploads of the same unchanged file run. How many embedding model calls happen the second time, and why?
3. Why is the ACL filter part of the SQL query, and why does the facade still re-check rows after?
4. A new version is being activated while a user searches. What guarantees they never see both versions?
5. Why does B own `embed_query` instead of letting C embed queries itself?
6. An engineer’s search returns 6 results when `k = 30`, but 30 allowed chunks exist. What is the likely cause?
7. Why is “3 results hidden by permissions” a leak?
8. Name the one ML model in B, and the number you use to prove it is worth it.

## 18. Integration with Component A 🔗

**This section overrides earlier parts of this document wherever they differ.** It records what
Component A (`component_a/`) really produces, and how B consumes it. It replaces the proposed A-to-B
input in section 6.1 and the manifest in 6.2. Where it differs from sections 4 (M1), 6, 8, 9 or 14, this
section wins. A's contract is `component_a/app/schemas/output.py` (`NormalizedDocument`, contract v1.0);
A owns it and B never edits or redefines it.

### 18.1 What changed compared with the earlier sections

| Earlier text | Now |
| --- | --- |
| `sections[]` with `level`, `title`, `page`, `char_start` from A | A sends no `sections[]`. B **derives** sections from heading blocks (18.4). |
| `tables[].header_row` | A calls it `headers`. B maps `headers` to `header_row` (18.6). |
| Table `caption` in the context header | A's `caption` exists but is **usually null**. Use it when present; otherwise the table's `heading_path` is the context. |
| `page_number` always set | **Only PDF** has a page number. DOCX, TXT, CSV and HTML have `page_number: null` and a locator instead (18.5). Chunks carry `page_start`/`page_end` **or** a `locator`, never neither. |
| Manifest `access_control` is the access list | The access list comes from A's signed `access_context["allowed_groups"]`. The manifest list can only **narrow** it (18.7). |
| Manifest supplies `tenant_id` | `tenant_id` comes from A. A manifest `tenant_id` or `document_id`, if present, must match A's. |
| `processing_status` may be anything but `completed` to reject | A only sends `completed` or `partial` (jobs that fail never reach B). |
| A's `security_status` is a scan result B checks | Only `passed` is accepted. |
| Page text is separate from table cells | A keeps tables **twice**: in `tables[]` and as `type: "table"` blocks inside the page text. B chunks tables from `tables[]` only and skips the table blocks for text. |
| Duplicate and version-conflict checks (`B_DUPLICATE_VERSION`, `B_VERSION_CONFLICT`) | A already assigns versions and never sends an identical document twice. These checks stay as defense in depth. |

### 18.2 Code and the single import rule

- B's input is A's `NormalizedDocument`, entered through `component_b/adapters/component_a.py`:
  `from_component_a(record, manifest, config) -> BInputDocument`. M1 `enrich(record, manifest, config)`
  calls it and returns `EnrichedDocument`.
- B takes A's models from **one** place, `component_b/a_schema.py`, which re-exports the pinned copy in
  `component_b/upstream/a_contract/` (section 28). B imports none of A's code and never changes `sys.path`.
  B has no `NormalizedDocument` of its own. Pass A's record as JSON or a dict: an instance of A's own
  class is a different type and is refused.
- `load_component_a(json)` parses a JSON record: an outcome record (A's file for stopped jobs, which has
  `error_code` and no `pages`) gives `B_UPSTREAM_INCOMPLETE`; anything that fails A's contract gives
  `B_INPUT_INVALID`, with field locations only and never document text.
- Config: `AdapterConfig(accept_partial=False)` in `component_b/config.py`.

### 18.3 Acceptance rules, in order

1. `processing_status` must be `completed`. `partial` is accepted only when `accept_partial=True`
   (default off; A also holds partial records back unless its own `allow_partial_delivery` is on). Any
   other value: `B_UPSTREAM_INCOMPLETE`, not retryable.
2. `security_status` must be `passed` and `redaction_status` must not be `failed`; otherwise
   `B_SECURITY_NOT_PASSED`, not retryable, no state change (report to A).
3. A manifest `document_id` or `tenant_id`, if given, must equal A's: `B_INPUT_INVALID`.
4. ACL (18.7): empty result is `B_ACL_MISSING`, resulting state `QUARANTINED`. Deny by default.
5. `trust_level` must be a valid enum value: `B_METADATA_INVALID`, `QUARANTINED`.
6. Offsets must verify (18.4): any mismatch is `B_INPUT_INVALID`.

`doc_type` comes from the manifest, else the folder rule table on the manifest `source_path`, else
`unknown` (flagged `doc_type_unknown`). A missing `effective_date` is flagged `effective_date_missing`.
A `partial` record that was accepted is flagged `partial_input`.

### 18.4 Offsets and sections (B's derivation)

- A guarantees `page.text == "\n\n".join(block.text for block in page.blocks)`. For each block B
  computes `char_start` (running position) and `char_end = char_start + len(text)`, moving 2
  characters between blocks, and checks `page.text[char_start:char_end] == block.text` and the
  `"\n\n"` separator. Offsets are into that page entry's text, which is A's final, normalized and
  redacted text.
- Sections come from heading blocks only: `title` (block text), `level`, `heading_path` (A's path,
  which ends with the heading itself), `page_number`, `locator`, `char_start`, plus `page_index` and
  `block_id`.

### 18.5 Locators

Every block gets a locator `{kind, start, end, ref, page_label}`:

- **PDF**: `page_number` is set and the locator is A's page location (`kind: "page"`).
- **Everything else**: A's `Location` for the block (`lines`, `paragraphs`, `rows` or `html_element` with
  an element `ref`), falling back to the page entry's location; plus `page_label`.

`ChunkRecord` has `page_start`/`page_end` (both `null` outside PDF) and `locator`. A chunk always has a
page or a locator. For a chunk covering several blocks the locator spans them (same kind, widest range;
two HTML elements keep the first element's `ref`). `metadata.trace_id` is A's `trace_id`, so B's logs join
A's traces.

### 18.6 Tables

- Blocks with `type == "table"` are marked `skip_for_text`. Tables are chunked **only** from
  `record.tables`, so a table is never indexed twice. A's table block text (`Header: value | ...`) is not
  used.
- Cell values are rendered exactly as A sends them (no whitespace normalization), so each cell
  segment of the chunk's `ChunkOrigin` equals A's value (section 25).
- `headers` becomes `header_row`. The header is repeated in every chunk, rows are never split, groups
  of 10 rows (fewer if the 400-token cap needs it).
- Section path and context header use the table's own `heading_path` (not a guess from the page);
  the caption is appended to the header when present. A table without a heading path uses the page or
  segment label.
- `page_number` is the table's page for PDF; for other formats the table `locator` is used.
- Each table's `page_index` is found from the page that holds its table block.

### 18.7 Access control

- `access_context["allowed_groups"]` maps to `"group:<name>"` (a name already starting with `group:` is
  kept). Other `access_context` keys (`visibility`, `supplied_by`) are not used for access.
- If the manifest gives `access_control`, the result is the **intersection**. The manifest can never add
  a principal that A did not allow. A manifest list of `[]` means nobody.
- Result sorted and de-duplicated. Empty result: `B_ACL_MISSING` (`QUARANTINED`).
- `access_context` is signed by A's upstream service. B treats `allowed_groups` as the verified source
  and does not trust a manifest to widen it.

### 18.8 Fields taken from A, from the manifest, and derived

- **From A:** `tenant_id`, `document_id`, `document_version`, `content_hash`, `title`, `language`,
  `source_type`, `trace_id`, `ingestion_id`, `provenance`, `warnings` (carried through unchanged, as A's
  objects with `code`, `page_number`, `message`), `errors`, `failed_pages`, pages, blocks, tables.
- **From the manifest:** `doc_type`, `trust_level`, `effective_date`, `owner_department`,
  `supersedes`, optional narrowing `access_control`, and `source_path` and `filename` (for folder rules and
  title fallback).
- **Derived by B:** `title` fallback (A's title, else the first level-1 heading, else the manifest file
  name, else the path's file name, else the `document_id`), `page_count`, `section_count`, flags.

### 18.9 Chunking on A's blocks

- Body text is the paragraph and list blocks under one `heading_path`. Heading blocks start a section but
  are not part of any chunk text. Blocks with no heading path become a synthetic section per page entry
  (`Page N`, or `Segment N` when there is no page number); these are never merged.
- Children never cross a page entry, so `page.text[char_start:char_end] == chunk.text` always holds.
  A sentence split by a page break is cut there.
- A paragraph ending in `:` stays with the block after it.
- A section under 40 tokens is merged into the next **sibling** (same parent heading). The merged parent
  keeps the next section's path and the header lists both titles (`A + B`). With no following sibling it
  stays alone.

### 18.10 Fixtures

`tests/component_b/fixtures/component_a/` holds copies of A's `contracts/pipeline/*.json` and
`contracts/samples/*.json`, a manifest for each, and test-only records: `handbook_pdf_v2.json` (version `v2`,
`revision`, "20 days" changed to "24 days", A's join rule intact) and `table_25_rows.json` (a 25-row table
with a caption, which A does not provide). `scripts/make_fixtures.py` rebuilds them; a test fails if a copy
drifts from A's file.

### 18.11 Not mapped, or still open

- A's `redaction_summary`, `mime_type`, `page.extraction_method` details and `failed` pages' error text are
  carried or ignored, not indexed.
- Block IDs are not stored on chunks. D's citation could show A's `block_id`; add it to `ChunkRecord` if D
  needs it.
- `access_context` has no agreed schema beyond `allowed_groups`; users, roles and departments are not
  mapped yet.
- A has no `doc_type`, `trust_level`, `effective_date` or `owner_department`; the manifest stays the only
  source (who fills it in is still open, section 16).

## 19. Store (M4 writer, step 1)

- Image: `paradedb/paradedb:0.28.4-pg17` ships both pgvector (0.8.7) and ParadeDB `pg_search` (0.28.4), so BM25 uses `pg_search` (no Postgres FTS fallback). `docker-compose.yml` runs it on host port 5433.
- Migrations: `component_b/store/migrations/*.sql`, applied in filename order by `python -m component_b.store.migrate` and recorded in `schema_migrations`.
- Indexes on `chunks`: HNSW (`vector_cosine_ops`), BM25 `USING paradedb (chunk_id, context_header, text)`, GIN on `access_control`, btree `(tenant_id, status, is_latest)`.
- `write_staging(conn, doc, parents, children)`: one transaction, `pg_advisory_xact_lock` on a hash of `document_id`, version check under the lock (same hash: duplicate no-op; different hash: `B_VERSION_CONFLICT`), then `INSERT ... ON CONFLICT DO NOTHING` of the documents row (STAGING) and all parents/children (status STAGING, `is_latest` false). Any other error rolls back and raises `B_INDEX_WRITE_FAILED` (retryable, state INDEX_FAILED). Tenant and ACL come from the enriched document.
- `ingest(record, manifest, dsn)`: M1 -> M2 -> M3 -> `write_staging`; duplicates return `B_DUPLICATE_VERSION` info without embedding. `PostgresEmbeddingCache` uses its own autocommit connection, so vectors survive a rolled-back write.

## 20. Lifecycle (M5)

- `component_b/lifecycle/states.py` holds `ALLOWED`, the one table of legal transitions; anything else raises `B_INVALID_TRANSITION`. Extra edges beyond section 9: `STAGING -> SUPERSEDED` (stored but older than the ACTIVE version), `CHUNKED -> INDEX_FAILED` (no source map), and retry edges `EMBED_FAILED -> CHUNKED`, `INDEX_FAILED -> EMBEDDED`, `QUARANTINED -> RECEIVED`. `DELETED` is terminal.
- `activate`, `delete`, `update_acl` and `purge_deleted` each take the per-document advisory lock and change state in one transaction. A partial unique index (`documents_one_latest`) makes two latest versions of a document impossible even if the code were wrong.
- `activate` runs post-write checks (chunks > 0, equals the count recorded by `write_staging`, every chunk has a vector), then supersedes the previous ACTIVE version and activates the new one. A version with an older `effective_date` than the ACTIVE one is stored SUPERSEDED, not latest, and flagged `effective_date_older_than_active`.
- `delete` does not promote an older SUPERSEDED version; that is a manual re-activation decision (not allowed by the state machine today).
- `update_acl` applies to all versions of the document and rewrites the ACL copy inside `chunks.metadata` too. An empty ACL is rejected (`B_ACL_MISSING`).
- `reconcile()` is read-only and returns mismatches for ACTIVE documents (chunk/parent counts, missing vectors, chunk status/latest flags, ACL drift). BM25 entries are not checked yet.
- `ingest()` now ends ACTIVE (or SUPERSEDED + flag). A duplicate version stuck in STAGING is activated without re-embedding.

## 21. Search facade (M6)

- `component_b/facade/` is the only read path. Every function takes a `SearchContext` first; a missing or incomplete context raises `B_CONTEXT_REQUIRED`, and empty or non-canonical principals `B_INVALID_REQUEST`, before any connection is opened.
- The permission filter is built in one function (`_permission_sql`): `tenant_id = ctx.tenant_id AND access_control && ctx.principals AND status AND (is_latest OR include_superseded) AND embedding_version = active`, parameterised. `include_superseded` adds SUPERSEDED rows (kept old versions) of documents the caller can already read; `status = 'ACTIVE'` alone would make it a no-op because superseded rows have status SUPERSEDED. Filters (`doc_type`, `trust_level`, `effective_on`, `include_superseded`) only add AND conditions; unknown keys such as `access_control` raise `B_INVALID_REQUEST`.
- Every returned row is re-checked in Python (tenant, ACL, status, latest, embedding version). A failing row is dropped and logged on `component_b.security` as `SECURITY ALERT`; the count goes to the `component_b.audit` log and never to the caller (`filtered_out_by_acl` is always null).
- `ctx.deadline_ms` covers the whole call (section 27); passing it raises `B_TIMEOUT` (retryable). Connection failures raise `B_BACKEND_UNAVAILABLE`.
- Vector search sets `hnsw.iterative_scan = strict_order` (pgvector >= 0.8) and a larger `hnsw.ef_search`. HNSW is approximate, so if it still returns fewer than `k` rows the facade completes the list with an exact scan of the already-filtered rows; if the deadline passes during it the call is `B_TIMEOUT`, not a short list.
- `query_vector` of the wrong dimension, or an explicit `embedding_version` that is not the active one, raises `B_EMBEDDING_VERSION_MISMATCH`.
- Vector and keyword lists are returned separately; RRF is Component C's job.
- DB role: migration 005 creates `b_facade` (NOLOGIN) with `SELECT` on `chunks` and `parent_chunks` only. Create a login role `IN ROLE b_facade` and point `B_FACADE_DATABASE_URL` at it. Sessions are also opened with `default_transaction_read_only=on`.
- Not stored in the tables, so not returned: `ChildChunk.split_reason` / `duplicate_of`, and `ParentChunk.locator` (non-PDF parents carry no page or locator).
- `get_neighbors` means the chunks with adjacent `ordinal` in the same section of the same document version.

## 22. Observability, edge cases and eval: what was built

**Observability (section 12).** `component_b/telemetry.py`: OpenTelemetry spans around each ingest stage (`b.ingest.M1_enrich` to `M5_activate`, attributes `b.request_id` = A's `ingestion_id`, `b.trace_id` = A's `trace_id`) and every facade call (`b.facade.<op>`). One JSON log line per facade call and per ingest on logger `component_b.calls` (`op, request_id, trace_id, tenant_id, k, returned, acl_dropped, embedding_version, took_ms, status`), never with chunk or query text. Query text is written only to `search_audit` (migration 006; `b_facade` may insert, `b_auditor` reads). The audit write is best effort: a failure is logged as `AUDIT WRITE FAILED` and does not fail the search (open question: fail closed?). Metrics (histograms, p95) are not exported yet; the log lines carry the numbers.

**Edge cases (section 14).** Fixtures `tests/component_b/fixtures/component_a/edge_*.json` (built by `scripts/edge_fixtures.py`) and `tests/component_b/test_edge_cases.py` cover each row. Where B differs from the table:

| Row | What B does |
| --- | --- |
| Table that spans two pages | A reports a table once per page. The adapter joins consecutive tables into one when all hold: next page, same header row and heading path, no caption on the continuation, first one is the last block of its page and the continuation is the first block of its page. The result is one table with `page_start` 1 and `page_end` 2, row groups never split, and a group that straddles the break stores both pages. A heuristic: A has no "continued" flag. |
| Chunk spanning a page break | Not produced. Children never cross a page entry (section 18.9), so each chunk has exactly one page and its text is an exact slice of that page. The page range lives on the **parent** (`page_start` 1, `page_end` 2). |
| Same paragraph repeated | Identical chunks in one section path are dropped (the first is kept); identical text in different sections is kept. Two identical paragraphs inside one chunk are not removed (that would break the exact-slice rule), and `duplicate_of` is not stored. |
| ACL with an unknown group | Accepted; with `AdapterConfig(known_groups=...)` set, the document gets the flag `acl_unknown_group:<group>` and a warning is logged. Without a list of known groups nothing is flagged. |
| Non-English text | Indexed; flag `language_not_english:<lang>` when A's `language` does not start with `en`. |
| HNSW index not ready | `health()` reports `degraded`; `vector_search` raises `B_BACKEND_UNAVAILABLE` (retryable); `keyword_search` works. |
| New version with older `effective_date` | Stored `SUPERSEDED`, not latest, flagged `effective_date_older_than_active` on the ingest result. |
| Two versions at the same moment | The per-document lock serialises them; the newer `effective_date` ends up latest. Equal dates: the one that activates last wins (not upload time). |

**Retrieval eval (section 13).** `eval/golden.jsonl` (38 questions) over A's fixtures plus four longer policy documents (`scripts/eval_corpus.py`), labelled by phrases that must appear in an answering chunk, so labels survive chunk size changes; `chunk_ids` are the ids at the default size (`eval/label.py`). `eval/run_eval.py` reports Recall@5, Recall@20 (hit rate: one fact per question) and MRR for `vector_search` and `keyword_search` separately, through the facade.

**Re-embedding (section 9.5).** `scripts/reembed.py` backfills `chunks.embedding_next` (768 dims) in a background thread while the current model serves, builds `chunks_embedding_next_hnsw`, evaluates both embeddings on the golden set through the facade (`facade.active.serving`), and with `--apply` (only if vector Recall@5 and MRR are not worse and nothing is missing) writes `index_config['active_embedding']`. The facade reads it (5 s cache), searches `embedding_next`, and `facade.embed_query` loads the new model. `--rollback` removes the row. Documents ingested during the backfill or after the flip get the right vector too (section 23.1). Limits: `embedding_next` is fixed at 768 dims.

## 23. Re-embedding writes, stored failures, delete promotion

### 23.1 Ingestion writes the active (and pending) embedding

- `store.embedding_config.write_targets(conn)` returns the ACTIVE embedding (`index_config['active_embedding']`, read fresh, no cache) plus the PENDING one (`index_config['pending_embedding']`) when it uses another column. `ingest` embeds the chunks once per target (cache keys include the version) and `write_staging` stores each vector in its column with its version (`embedding`/`embedding_version`, `embedding_next`/`embedding_next_version`). `chunks` allows either column to be NULL, but not both (`chunks_has_a_vector`).
- `scripts/reembed.py` sets `pending_embedding` before the backfill and clears it in `finally`, so a document ingested during the backfill is not missing from the new index. `--apply` flips `active_embedding`.
- `activate` and `reconcile` check the vector column of the ACTIVE embedding. If the flip happens between embedding and activation, the version ends INDEX_FAILED (retryable) instead of going live without a searchable vector.
- `reembed.py --rollback` refuses while non-deleted chunks have no built-in vector (`--force` overrides).
- The embedding cache column is `vector` of any dimension, so the next model is cached too.

### 23.2 Failure states are stored

| State | When | Stage |
| --- | --- | --- |
| QUARANTINED | no readable ACL, invalid metadata | M1 (from RECEIVED) |
| EMBED_FAILED | model failed after 3 attempts | M3 (from CHUNKED) |
| INDEX_FAILED | write rolled back, or post-write check failed | M4 (from EMBEDDED) / M5 `activate` (from STAGING) |

- `documents` gets `error_code`, `error_message` (max 500 chars; ids, stage and exception class only, never document text), `error_stage`, `error_retryable`, `failed_at`. A check constraint requires `error_code` and `failed_at` in these states. An empty ACL is allowed only in these states; `trust_level`, `doc_type`, `title` and `chunker_version` may be NULL there.
- `lifecycle.record_failure` writes the row under the per-document advisory lock, validates the transition against the state machine, and only overwrites nothing, an earlier failure or a STAGING row. ACTIVE, SUPERSEDED and DELETED rows are never touched. `ingest` calls it before re-raising the `BException`; a problem while persisting is logged and never hides the original error. `activate` persists its own post-check failure (`mark_staged_failed`) and marks the version's chunks INDEX_FAILED.
- Not persisted: errors without a failure state (`B_INPUT_INVALID`, `B_VERSION_CONFLICT`, ...).
- Never searchable: search needs chunk status ACTIVE (or SUPERSEDED with `include_superseded`), and failed documents have no such chunks.
- Re-ingesting the same version replaces the failed row inside `write_staging`'s locked transaction.
- `lifecycle.list_failed(conn, tenant_id)` lists a tenant's failed documents, newest first. `facade.health()` has `documents_by_state` (from the view `document_state_counts`, the only document data the read-only `b_facade` role can see).

### 23.3 Deleting the latest version

`delete(conn, document_id, version)` on the ACTIVE latest version: in the same transaction, after marking it DELETED, the most recent non-deleted SUPERSEDED version (`effective_date DESC NULLS LAST, created_at DESC, document_version DESC`; it must have chunks and a vector for the active embedding) becomes ACTIVE + `is_latest`, on the document and all its chunks (new transition SUPERSEDED to ACTIVE). If none qualifies, the document has no searchable version. Deleting a SUPERSEDED version, or all versions (`version=None`), promotes nothing. The result is a list of deleted versions with a `.promoted` attribute.

## 24. Generations

Closes integration risk register item 2 and B remediation item 1. Before this, `check_version` compared A's original-bytes `content_hash` at (document_id, document_version) *before* enrichment, so a reprocessing of the same bytes under a new ACL or policy could be reported as a duplicate (or an old staging activated), and the key had no tenant.

### 24.1 Validate first

`ingest` runs the adapter and M1 before any duplicate or version decision: tenant match, `completed`, security passed, ACL resolved (empty means quarantine), trusted manifest with `trust_level`. Input that fails is never a duplicate. Errors that are not failure states (held or outcome records, partial input, tenant mismatch, security not passed) write nothing at all.

### 24.2 Identity

A *generation* is one indexed rendition of (tenant_id, document_id, document_version). `component_b/generation.py` (pure functions):

| Field | Definition |
| --- | --- |
| `protected_digest` | sha256 of A's final protected page texts in order (length-prefixed), the text B indexes. NOT A's `content_hash`, which is kept as `documents.original_content_hash` |
| `acl_digest` | sha256 of the sorted, de-duplicated principals |
| `policy_digest` | sha256 of trust_level, doc_type, effective_date, A's `security_policy_version` and `redaction_policy_version` (provenance) |
| `chunker_version`, `embedding_version` | the chunker constant and the ACTIVE embedding version |
| `representation_id` | optional. None until A sends a representation descriptor; B never invents one. When present it is stored and part of the hash |
| `generation_id` | sha256 over all of the above plus tenant_id, document_id, document_version |

`EnrichedDocument.generation` carries them. `chunk_id` and `parent_id` hash `tenant_id` and `generation_id` as well, so they are identical for identical generations and differ otherwise (chunker output golden files were regenerated: only ids changed).

### 24.3 Decisions

`writer.decide` (pure) applied under the per-(tenant, document) advisory lock, in this order:

1. The same generation is ACTIVE or SUPERSEDED: **duplicate**, nothing written, nothing embedded (an early lock-free check avoids chunking and embedding; the locked check is authoritative).
2. A live generation of the same version exists and the input's `provenance.ingested_at` is older than its `source_ingested_at`: **B_STALE_GENERATION**. An older generation is never reactivated by a retry. A newer STAGING generation blocks older input in the same way. A generation that was **replaced** needs an input strictly newer than everything stored for the version: a manifest-only change keeps A's `ingested_at`, so an equal timestamp is treated as a retry of the earlier job (also after the replacement was deleted). Nothing is written, not even a failure row.
3. The same generation is STAGING (crash before activation): resumed without re-embedding. It was staged with the ACL that gave it this generation_id, so it is the intended ACL. The same generation deleted on purpose (`delete`) stays deleted: duplicate.
4. Otherwise a **new generation**: staged, then `activate` replaces the live generation of that version in ONE transaction. The old generation becomes DELETED with `replaced_by`; the new one takes its state and `is_latest`. After the commit nothing of the old generation is searchable. A changed ACL or policy alone makes a new generation and reuses cached embeddings (the cache key is the text and embedding version). A generation that was only replaced can be staged again by a strictly newer input (widening the ACL back takes a new A ingestion, not only a manifest edit).

Staging recovery: `write_staging` discards STAGING rows of other generations of the same version, and `activate(expected_acl_digest=)` (which `ingest` always passes) discards a staged generation whose `acl_digest` differs and raises B_STALE_GENERATION. A crash after staging can therefore never activate that staging later with old permissions. A failed attempt to replace a generation (EMBED_FAILED, INDEX_FAILED) is stored as a failed row of the new generation; the live one keeps serving. At most one failed row is kept per version. A failure before a generation exists (quarantine in M1) uses `generation_id = 'unresolved'`.

`IngestResult(status, generation_id, previous_generation_id, error)` with status `activated`, `duplicate`, `replaced`, `rejected`, `quarantined`. `raise_errors=False` returns failures as results (`quarantined` for a QUARANTINED outcome, `rejected` for everything else); the default raises `BException` as before. `B_VERSION_CONFLICT` is no longer raised by ingest.

### 24.4 Keys (migration 008)

- `documents` PRIMARY KEY (tenant_id, document_id, document_version, generation_id); `parent_chunks` and `chunks` carry `generation_id` and reference that four-column key (ON DELETE CASCADE). `documents.content_hash` is renamed `original_content_hash`; new columns `protected_digest`, `acl_digest`, `policy_digest`, `embedding_version`, `representation_id`, `source_ingested_at`, `replaced_by`.
- Partial unique indexes: one latest per (tenant_id, document_id); one ACTIVE/SUPERSEDED generation and one STAGING generation per (tenant_id, document_id, document_version).
- The advisory lock key hashes tenant and document. Lifecycle functions filter on tenant and generation; `activate`, `delete` and `update_acl` take `tenant_id=` and refuse a `document_id` that exists in several tenants when it is not given. The facade queries already filtered on tenant; `get_neighbors` also joins on `generation_id`.
- Existing rows get `legacy-<sha256>` generation ids and `legacy` digests; their chunk ids are not rewritten. The next ingest creates a real generation and replaces the legacy one. Rollback SQL is in the migration header.

### 24.5 Open points

- The manifest carries no revision, so two manifest versions applied to the same A record cannot be ordered by time. A retry of an already replaced generation is refused, but a queued job with an older manifest that never ran before, or whose replaced row `purge_deleted` has removed, would be accepted. A manifest revision (platform AccessSnapshot `policy_revision`) would close this.
- `update_acl` changes the ACL in place and stores the new `acl_digest`, but does not change the `generation_id` (chunk ids stay). The next ingest of the *original* input is a duplicate of that generation.
- Reprocessing that produces an empty ACL is quarantined, but the live generation of that version keeps serving (the failed row is stored beside it). Whether a quarantine should also withdraw the live generation is a policy question for the lead.
- A representation descriptor from A (blueprint "Representation") is not available yet: `ingest(..., representation_id=)` stores and hashes one when given.
- `embedding_version` is part of the identity, so switching the active embedding makes the next ingest of the same input a new generation (it reuses nothing but cached vectors of the new version).

## 25. ChunkOrigin (source maps)

Closes integration risk register item 3 and B remediation item 2. Contract `component-b.chunk-origin.v1` (`contracts/schemas/ChunkOrigin.schema.json`, examples in `contracts/fixtures/b_origin/v1/`). One record per chunk, so that D and E can prove which exact source span supports a claim.

**All offsets are Unicode code points (Python `str` indices), half-open.** They are not bytes or UTF-16 units; a consumer in another language must convert.

| Field | Meaning |
| --- | --- |
| `chunk_id`, `generation_id` | the chunk and the generation it belongs to (section 24) |
| `representation_id` | null until A sends a representation descriptor |
| `exact_digest` | sha256 of the chunk text exactly as stored. Use this for integrity |
| `text_hash` | sha256 of the *normalized* text (whitespace collapsed). Used for dedup, not integrity |
| `source_block_ids` | A's block ids, ordered (same as `metadata.source_block_ids`; for a table chunk, the table blocks of the whole table) |
| `segments` | ordered, no gaps or overlaps, covering the whole chunk text |
| `page_start`, `page_end`, `heading_path` | as on the chunk (`heading_path` is its `section_path`) |

Segment kinds:

- `text`: `block_id`, `page_index`, `page_number`, `locator`, `block_start`, `block_end`. The offsets are in A's protected **page** text, and `page_text[block_start:block_end] == chunk_text[chunk_start:chunk_end]`.
- `cell`: `table_id`, `row_index`, `column_index`, `column` (header name; names can repeat, so `column_index` is the key), `page_index`, `page_number`, `locator`. The chunk interval is exactly A's cell value. For a continued table every cell points to A's **original** table, row and page, never the merged table. Empty cells have no segment.
- `rendered`: `role` `header` (the header line, repeated in every chunk of the table) or `separator` (` | `, newlines, the blank line between blocks). **Not source: never cite it.** A claim that rests only on rendered text is unsupported; to cite a column name, use A's `headers` through `table_id`.

**Construction and refusal.** The chunker records where each chunk was taken from and builds the segments from those positions; it never searches for a value, so repeated values are not a problem. Every slice and cell is then checked against the source. A contradiction (text differs, a block or table id that is not unique, a table whose page disagrees with the page of its table block, a cell without a column) raises `B_SOURCE_MAP_AMBIGUOUS`: it is logged, the document is `INDEX_FAILED`, nothing is embedded or activated, and a live generation of that version keeps serving.

**Storage and access.** Migration 009 adds `chunk_origins`, written in the same transaction as its chunk and removed with it. `get_origins(ctx, chunk_ids)` applies the same tenant, ACL, status and embedding filter as `get_chunks`; unknown and forbidden ids are absent. A map whose `exact_digest` no longer matches the stored chunk is not served. Treat an absent origin as unsupported.

**Changes to `ChunkRecord`.** `char_start` / `char_end` are now nullable and null for table chunks (before: 0, 0). Chunker version is `chunker-1.1.0`: chunk ids changed, and re-ingesting a stored document creates a new generation that has origins. Documents indexed earlier have no origins until then.

## 26. Public contract v1 (for C and the platform)

Closes B remediation item 3 on B's side. Schemas: `contracts/schemas/`. Recorded examples and the blueprint row mapping: `contracts/fixtures/b_facade/v1/`. C and D own their adapters.

**SearchContext** (from the gateway's verified identity):

| Field | Type | Rule |
| --- | --- | --- |
| `tenant_id` | str | required |
| `principals` | list[str] | non-empty; each `group:<name>`, `user:<name>` or `role:<name>`, no surrounding space. Matched exactly against the chunk ACL; B never adds or guesses a prefix (`hr` is refused). Ingestion only writes `group:` entries today, so `user:` and `role:` match nothing yet |
| `request_id` | str | required; echoed in responses and errors |
| `deadline_ms` | int | positive; a strict integer (no bool, str or float) |
| `trace_id` | str or null | optional; used for the span, log and audit row |

**SearchResponse** carries `schema_version: "component-b.search.v1"`. Existing fields keep their names. Additions in this version: `schema_version`, and `chunk.generation_id` on every `ChunkRecord`. All contracts reject unknown fields, so a reader that validates strictly must update its copy.

**Error envelope.** Failures are raised as `BException`; `.error` is a `BError`: `error_code`, `message`, `retryable`, `stage`, plus nullable `document_id`, `document_version`, `resulting_state`, and `request_id`, `index_version`, `took_ms` (always set by the facade, section 27). Messages name ids, fields, versions and limits, never document text, query text or connection details.

**Indistinguishable denial.** `get_chunks`, `get_parent`, `get_neighbors`, `get_origins` and `lookup_by_revision` filter in SQL and answer an unknown, forbidden, other-tenant, deleted or replaced id the same way: the same empty value, no error, no count, the same statements run and the same audit shape. This removes observable branches; it is not a constant-time guarantee (the database still does slightly different work for an id that exists).

**Registry lookup.** `lookup_by_revision(ctx, items, include_superseded=False)`, `items` being 1..50 of `(document_id, document_version, generation_id, chunk_ids?)`, returns a `RevisionLookupResponse` (`component-b.lookup.v1`): per readable item its `ChunkRecord` + `ChunkOrigin` pairs. Same permission filter as search (only the latest version unless `include_superseded`). Unreadable items are absent. A chunk without a valid source map is left out. More than 1000 chunks in one call is `B_INVALID_REQUEST` (pass `chunk_ids`); nothing is truncated. D and E reach it through the platform adapter and never read B's tables.

## 27. Query consistency, deadlines and concealment

Closes B remediation item 4.

**One reading of the active version.** A model switch (section 9.5) can happen between embedding a query and searching with it.

| Call | Behaviour across a switch |
| --- | --- |
| `vector_search_text(ctx, query_text, k, filters)` | Reads the active version once, embeds with that model, searches that model's vectors. Never mismatches: a request in flight finishes on the version it started with |
| `embed_query_versioned(text)`, then `vector_search(..., embedding_version=...)` | The version given is compared with the database (not the 5 s cache). After a switch: `B_EMBEDDING_VERSION_MISMATCH`, `retryable: true`. Embed again and retry |
| `vector_search` without `embedding_version` | Only a dimension change is detected (also retryable). A switch to a model of the same dimension is **not**: always pass the version |

`embed_query` still returns a bare vector. `keyword_search` and the id lookups may use a version reading up to 5 s old; they compare no vectors.

**Input checks** run before any query: `k` 1..200, `query_text` non-blank, `query_vector` finite numbers (`B_INVALID_REQUEST`); `deadline_ms` a positive integer (`B_CONTEXT_REQUIRED`, as before). Vector dimension and version need the active version, so they are checked after that one read.

**Deadline.** `deadline_ms` counts from the start of the call, including query embedding. What is left is recomputed before every query and set as its `statement_timeout`. A result that is ready late is discarded: `B_TIMEOUT`, `retryable: true`. Not covered: opening a connection is bounded in whole seconds (at least 2), a running model inference is not interrupted (the call fails after it), and the audit write that follows has its own 2 s limit so that timeouts are still recorded.

**Envelope.** `SearchResponse` and `RevisionLookupResponse` carry `request_id`, `index_version`, `embedding_version`, `took_ms`; every facade `BError` carries `request_id`, `index_version`, `took_ms`. The list and parent reads return plain values as before.

- `index_version` = `<embedding_version>|bm25-v1|gen:<digest>`. `bm25-v1` names the BM25 index definition. `gen` is the first 16 hex characters of the SHA-256 of the sorted `generation_id`s in the answer, `none` when it has none: it covers only what the caller was given. The embedding version itself contains `|`, so read `embedding_version` rather than splitting.
- `request_id` is `"unknown"` when there was no context to take it from (including `embed_query*`). The version part is `unknown` when the call failed before reading it.
- An unexpected exception becomes `B_BACKEND_UNAVAILABLE`, not retryable, `internal error: <class name>`: never its text, and no chained cause.

**Concealment.** ACLs are per document, so a parent section cannot mix them through ingestion. `get_parent` does not rely on that: it returns the text only if the child is visible **and** every chunk of the section is in the caller's tenant and ACL, else `None`, with the same audit shape as an unknown id. The text is never trimmed. `get_neighbors` filters each neighbour. Chunk text is in neither `search_audit` (the caller's own query text, ids and filters only) nor the logs. Overlapping child text is safe only while ACLs are per document: per-section ACLs would need parents and overlap built per ACL scope.

## 28. Packaging, tests and A's pinned contract

Closes B remediation item 5 together with section 29.

**Pinned copy of A's schema (temporary).** `component_b/upstream/a_contract/` holds A's `NormalizedDocument`, its nested models and validators, the constants and code enums they use, and A's exported JSON Schema, all from **A commit `8de33b3`**. `releasable()` is not copied. It exists only until A publishes its schema as an installable package; then delete the folder and depend on the package.

**Action for the team lead: tell A's owner** that B carries this copy, that any change to `component_a/app/schemas/output.py`, `errors.py` or the exported schema must be announced to B, and that B asks for a schema-only package (models and JSON Schema, no scanner or OCR dependencies). `tests/component_b/test_a_contract_drift.py` compares the copy with A's files by syntax tree and fails naming what changed; it skips where `component_a/` is absent.

**Packaging proof.** `python scripts/packaging_smoke.py` builds the wheel, installs it (versions from `uv.lock`) into a new virtualenv outside the repository that also holds an unrelated package called `app`, then validates an A fixture through the adapter and chunks it with no database. `tests/component_b/test_packaging.py` runs it (marker `packaging`; deselect with `-m "not packaging"`).

**Tests** live in `tests/component_b/` with their own `conftest.py`, so the ParadeDB fixtures are visible to B's tests only: `pytest tests/component_b`. There is no `tests/conftest.py`. Development tools (pytest, hypothesis, testcontainers, jsonschema, ruff) are the `dev` dependency group (`uv sync`), not runtime dependencies.

## 29. Startup readiness

`facade.check_ready()` returns `Readiness(ready, reasons)`; call it at startup. The reads run it themselves until it passes.

| Check | Not ready when |
| --- | --- |
| Extensions | `vector` or `pg_search` is not installed |
| Migrations | any `component_b/store/migrations/*.sql` is not in `schema_migrations` (010 lets `b_facade` read it) |
| Active embedding | the setting is invalid, `chunks` has no vector column of its dimension, or there are ACTIVE chunks and none carries the active version |
| Facade role | `b_facade` is missing, has administrative attributes, or its privileges on the `public` schema's tables, views and sequences are not exactly those of migrations 005-010; or a non-superuser login made from it holds more |

- While not ready, `vector_search`, `vector_search_text`, `keyword_search` and every read by id raise `B_BACKEND_UNAVAILABLE` (retryable), `facade not ready: <reason>`. `health()` reports `not_ready` with the reasons in `problems`; an unreachable database is still `down`.
- A failed check is repeated on the next call, so fixing the cause needs no restart. A passed one is remembered per connection settings; `health()` and `check_ready()` run it again and can withdraw it. Call one of them periodically to catch later drift.
- A missing or building HNSW index stays `degraded`, not `not_ready`: keyword search still works.
- The grant check is about `b_facade` and logins made from it. A facade pointed at a superuser or table owner is not detected: deploy with a login `IN ROLE b_facade`.
- Not checked: functions, other schemas, other databases.

