# Integration blueprint · grounded-rag-harness

**Decision — hold integration.** The ingestion boundary accepts examples. Retrieval cannot yet call the actual search facade reliably, and an assessment cannot yet establish publishable support end to end. All actions below are proposals. P0 blocks integration, P1 blocks release, P2 improves maintenance. [Ranked risks](INTEGRATION_RISK_REGISTER.md)

## Snapshot and evidence

Remote origin at inspection. Each linked owner report lists exact source paths, correction scope and tests. Counts are test_*.py modules, not passing tests. Owners are functional assignments. No individual assignment inferred from commit authors. The requester identifies D’s owner as project lead.

Component | Remote branch | Tip | Directory | History and tests
---|---|---|---|---
[A](reports/COMPONENT_A_INTEGRATION_REMEDIATION.md) | origin/component-a | 8de33b3 | component_a/ | 5 commits beyond main, 15 modules
[B](reports/COMPONENT_B_INTEGRATION_REMEDIATION.md) | origin/component-B | 81e2a38 | component_b/ | 10 including A, 14 root modules
[C](reports/COMPONENT_C_INTEGRATION_REMEDIATION.md) | origin/component_C | 5c4755a | c_retrieval/ | 2 independent commits, 11 root modules
[D](reports/COMPONENT_D_INTEGRATION_REMEDIATION.md) | origin/Component-D | 60ce350 | component_d/ | 1 beyond main, 17 modules
[E](reports/COMPONENT_E_INTEGRATION_REMEDIATION.md) | origin/Component-E | a2425d6 | component_e/ | 35 beyond main, 10 modules

Main 4fc20b9 contains README.md and .gitignore. Local main matches. Clean checkout feature/component-e/runtime-correctness at 413c854 has identical files to remote E. Local Component-E and its tracking ref remain at b4e0235. A and D tracking refs match. Cached feat/component-c-retrieval at 1ba085f is obsolete and B lacked a tracking ref. Remote heads and isolated object reads supplied the missing trees. No checkout or ref refresh. No common application bootstrap, shared runtime package or central owner roster identified.

### What was actually exercised

Archived snapshots, CPython 3.12.13 and Pydantic 2.14.4. Adapter probes used synthetic context. This interpreter is outside A’s declared full runtime.

- Seven A pipeline JSON records loaded through B’s load_component_a and from_component_a with an approved test manifest. Included redacted DOCX, scanned PDF, handbook PDF/HTML/DOCX, CSV and TXT. No scan, embedding or database write.
- C’s default parser given a B-shaped mapping with nested group:g, source_block_ids and a line locator returned empty ACL, unknown source type and null block/location. This isolates field loss. A live facade call was not run.
- Actual C to_dict output for generated PDF page 1 and TXT with null page failed D CRetrievalResult validation on block_id and location. TXT also failed integer page validation. D’s dictionary adapter accepted both but lost both anchors.
- E unittest component_e.tests.test_retrieval passed one test against current C with MockKB. A minimal D ok/sufficient envelope without a map became insufficient with no package in E. This verifies a guard, not the existence of a working producer.
- No full suites, dependency resolution, live services, database, inference, scanner or production HTTP tests. Existing audit documents and examples are design evidence only.

## Two entry points and one release authority

```text
trusted intake → A scan / protect → B index / activate → authorized store
                      ↓                       ↓
                protected sources → platform registry and grants
                                              ↓
caller → authenticated host → E run → C retrieve ⇄ B read facade
                               ↑        ↓
                               └─ result┘
                               E → D assess ← authority / verifier
                               E ← decision + support (proposed)
                               E → C refine if bounded gaps remain
                               E → provider → verify → commit → caller
```

A–B is a forward record handoff. B imports A schemas and returns an indexing outcome to intake, with no A callback established. B–C is bidirectional in design but C’s adapter assumes a different API. C–E uses a real callable. C–D is a data dependency mediated by E, including reverse refinement. D–E requires injected assessment and support conversion. A–E and B–E are indirect source relationships. B–D supplies authority inputs only via a proposed trusted registry. No direct A–C or A–D RPC or return channel found. No direct E SQL access is needed. The two-neighbor premise describes a possible conceptual ring A–B–C–D–E–A, but misses E’s direct call to C and overstates E–A. Do not add calls to satisfy a count.

A owns intake tracking, B owns durable index generations and activation, C owns attempt-local search and filtering, D owns assessment-local caches and decisions, E owns run state, recovery, budgets and publication. The lead must assign platform ownership for authentication, manifests, authoritative snapshots, provider configuration and service startup. Keep scanner retries with A, transaction recovery with B, bounded search with C and stage limits with D. E alone schedules a new query attempt. Pass decreasing deadlines and cancel exhausted work. No cross-store atomicity assumed.

## Interface matrix

Current shapes on the left, required consumer semantics on the right. “Proposed” means absent today. EXACT applies only to the listed property. Evidence paths are indexed in each linked owner report. H/M/L indicate impact of an incorrect migration.

Source | Destination | Source field | Source type | Expected field | Expected type | Meaning | Status | Transformation | Owner | Priority | Regression risk
---|---|---|---|---|---|---|---|---|---|---|---
A|B|completed document|NormalizedDocument v1.0|document|same model|protected input|EXACT|validate exported JSON|B|P1|M
A|B|HeldRecord / OutcomeRecord|union|document|NormalizedDocument|eligibility|INCOMPATIBLE|separate stream|A|P0|H
A|B|allowed_groups|strings|principals|string list|group scope|CONVERTIBLE|prefix once and intersect|B|P0|H
A|B|content_hash|str|generation identity|str|original vs protected|AMBIGUOUS|add representation descriptor|A|P0|H
A|B|document_id + version|strings|unique key|SQL pair|tenant scope|AMBIGUOUS|scope by tenant or prove uniqueness|B|P0|H
A|B|none|absent|manifest.trust_level|enum|source trust|MISSING|supply approved trusted manifest|Platform|P0|H
A|B|continued table|rows|merged table|rows|original cell identity|LOSSY|retain reverse map|B|P0|H
B|A|IngestResult|record|delivery acknowledgement|proposed record|activation vs duplicate|MISSING|route via intake keyed by generation|Platform|P1|M
C|B|query,filt,k|str,filter,int|ctx,text,k|SearchContext,str,int|keyword call|INCOMPATIBLE|build context first|C|P0|H
C|B|query|str|query_vector|float sequence|vector input|INCOMPATIBLE|call embed_query|C|P0|H
C|B|none|absent|embedding_version|str keyword|active model|MISSING|bind revision to embedding|C|P0|H
C|B|ids,filt|sequence,filter|ctx,ids|context,sequence|hydration|INCOMPATIBLE|scoped call|C|P0|H
C|B|filter principals|collection|principals|list[str]|permissions|CONVERTIBLE|canonicalize trusted groups|C|P0|H
C|B|remaining budget|duration|deadline_ms|positive int|time left|CONVERTIBLE|recompute before calls|C|P1|H
C|B|top_k|int|k|1..200|result cap|CONVERTIBLE|validate before search|C|P1|M
B|C|results|SearchResponse|hits|iterable|ranked output|INCOMPATIBLE|check status then unwrap|C|P0|H
B|C|chunk.chunk_id|str|chunk_id|str|hit identity|CONVERTIBLE|flatten nested hit|C|P0|H
B|C|metadata.access_control|list|access_control|collection|authorized scope|LOSSY|read nested explicitly|C|P0|H
B|C|source_block_ids|list[str]|block_id|str?|block lineage|LOSSY|preserve full set|C|P0|H
B|C|page_start/end|range|page_number|int?|physical page|LOSSY|carry range when multiple|C|P0|H
B|C|locator|structured|location|dict?|source coordinates|CONVERTIBLE|map per kind|C|P0|H
B|C|metadata dates|date|metadata|JSON|wire dates|CONVERTIBLE|ISO serialization|C|P1|M
B|C|BError.retryable|bool|ErrorInfo.retryable|bool|retry eligibility|EXACT|preserve with safe code|C|P1|M
E|C|query|str up to 16384|query|str up to 2000|request bound|INCOMPATIBLE|reject oversize before dispatch|E|P0|M
E|C|attempt|int ≥1|refinement ordinal|int ≥0|attempt counter|CONVERTIBLE|subtract one once|E|P1|M
C|E|completed result|RetrievalResultSet|upstream|raw object|D input|EXACT|retain immutable snapshot|E|P1|M
C|E|error|ErrorInfo|noncompleted reference|reference|retry detail|LOSSY|preserve safe cause|E|P1|H
C|D|query_id|str|request_id|str|run correlation|CONVERTIBLE|bind to E run|E|P0|H
C|D|retrieval_strategy|keyword/hybrid|retrieval_strategy|same literals|search mode|EXACT|preserve case|D|P1|L
C|D|document_version|str|document_version|nonempty str|active version|AMBIGUOUS|reject invented v1|C|P0|H
C|D|page_number|int?|page_number|strict int|physical page|INCOMPATIBLE|nullable validated coordinate|D|P0|H
C|D|block_id|str?|block_id|forbidden|block anchor|INCOMPATIBLE|version strict reader|D|P0|H
C|D|location|dict?|location|forbidden|nonpage anchor|INCOMPATIBLE|carry into citations|D|P0|H
C|D|status|four literals|status|same literals|retrieval outcome|EXACT|validate error/result consistency|D|P1|M
D|C|missing_information|strings|refinement|structured request|gap feedback|CONVERTIBLE|scope gaps via E|E|P1|M
E|D|upstream|C object|result|CRetrievalResult|wire validation|CONVERTIBLE|serialize and wrap attempt after D fix|E|P0|H
E|D|run attempt|int ≥1|attempt|int ≥1|snapshot order|EXACT|check monotonicity|E|P1|M
D|E|assessment_id|str|package.revision|str|decision version|EXACT|check equality|E|P0|H
D|E|conditionally_sufficient|enum|releasable|sufficient only|publishability|INCOMPATIBLE|refuse or refine|E|P0|H
D|E|CitationRef|record|requirement spans|bound intervals|claim support|MISSING|emit trusted sidecar|D|P0|H
D|E|context_ref|str|full envelope|object|decision details|LOSSY|resolve and validate full record|E|P0|H
B|D|search metadata|record|source_registry|trusted provider|authority|MISSING|inject scoped lookup|Platform|P0|H
D|B|source lookup|provider request|scoped read|context + ids|identity|AMBIGUOUS|bind caller through registry|Platform|P0|H
A|E|protected blocks|ordered records|source binding|Grant + document|access and lineage|CONVERTIBLE|attach authenticated grant|Platform|P0|H
E|A|source reference|ids|protected artifact|registry lookup|original evidence|MISSING|resolve via host without reingestion|Platform|P0|H
B|E|normalized hash|str|exact digest|str|text integrity|INCOMPATIBLE|publish exact digest separately|B|P0|H
B|E|page offsets|int pair|chunk span|int pair|text coordinates|AMBIGUOUS|translate through verified map|E|P0|H
B|E|table offsets|0,0|cell span|nonempty interval|row proof|LOSSY|publish cell lineage|B|P0|H
E|B|lease|runtime object|SearchContext|scoped record|revalidation|CONVERTIBLE|resolve current generation through host|Platform|P0|H

## Proposed canonical contracts

Keep producer-owned models and export versioned JSON schemas and golden fixtures beside them. B's contracts/schemas and D's component_d/schemas are separate exports. C’s result and D’s copied CResultItem already drifted. E’s Package represents disclosure proof, whereas D’s EvidencePackage represents an assessment. Use one D-owned support exchange and translate into E’s internal model. A new common runtime library would introduce coupling to incompatible environments.

Rules for every row below. Keep existing identifiers and version literals on legacy payloads. New records carry schema_version:string with a producer-qualified major. Use a new major for stricter required data or changed semantics. Add optional data only after readers accept it, using a separate companion where strict readers reject extras. Test old and new consumers before switching writers. Keep pinned readers during migration. Reject unsupported versions, missing security data and ambiguous downgrades. Roll back the writer and matching generation together. No fabricated defaults.

Notation s = nonblank JSON string, i = integer excluding boolean, b = boolean, f = finite number, [] = array, ? = nullable. Fields in the optional column may be absent. These are minimum exchange requirements, not replacement definitions of the existing payloads.

Contract / owner → consumers | Required fields and types | Optional | Validation and migration
---|---|---|---
NormalizedDocument 1.0 / A → B, registry | document_id, tenant_id, document_version, content_hash:s, pages:object[], provenance,access_context:object | format-specific metadata per A | preserve exact A export, completed and authorized only
Representation / A → B,D,E | tenant_id, document_id, document_version, ingestion_id, representation_id, protected_digest, policy_version, extractor_version, lineage_ref:s | warning_codes:s[] | unique immutable generation, match protected artifact, companion v1
IngestionManifest / B → intake, B | trust_level:s | narrower grants per B | approved, draft, external or archived from trusted issuer only
ActivationReceipt / B → intake | representation_id, tenant_id, status:s | error:Fault | proposed v1, idempotent activation or duplicate, never acknowledge staging as live
ChunkOrigin / B → C,D,E | chunk_id, representation_id, exact_digest:s, source_block_ids:s[], segments:object[] | page_start/end:i, table_id:s, row:i, column:s, heading_path:s[] | each segment maps chunk [start,end) to exact source interval or explicit cell, reject unmapped support, companion v1
SearchContext / B → C, registry | tenant_id, request_id:s, principals:s[], deadline_ms:i | trace_id:s in transport | positive remaining time, authenticated principals, existing facade
SearchResponse / B → C | status:s, results:{chunk:ChunkRecord,score:f,rank:i}[] | error:BError | positive ranks, validated request correlation, reject partial errors unless agreed
RetrievalRequest / C → E | request_id, trace_id, query:s, identity:{tenant_id,user_id:s,subjects:s[]}, budget:{deadline_ms,max_chunks:i} | refinement:{attempt:i,missing_information:s[],seen_chunk_ids:s[]} | serialize sets deterministically, enforce approved limits
RetrievalResultSet / C → E,D | query_id, original_query, retrieval_strategy, status:s, results:ResultItem[], warnings:s[], status_reason:s?, error:object? | new origin reference in next version | preserve current output including nullable keys, version wrapper separately
ResultItem / C → D,E | chunk_id, document_id, document_version, text:s, page_number:i?, block_id:s?, location:object?, parent_id:s?, section_path,sub_query_ids:s[], vector_score,keyword_score:f?, fused_rank:i, provenance,metadata:object | range extension | page ≥1 when present, typed location for nonpage evidence, never infer physical page
RetrievalSnapshot / D → E adapter,D | attempt:i, result:RetrievalResultSet | trace context outside | attempt ≥1, introduce v2 for current C, retain v1 PDF reader
AssessmentEnvelope / D → E | assessment_id:s, package:{request_id,processing_status:s,evidence_status:s?,citations:object[],missing_information:s[],conflicts:object[],decision_details:object,error:object?} | additional D package fields per schema | component-d.assessment.v1, processing ok/error independent of evidence status
SupportMap / D → E | request_id, question, assessment_id:s, attempt:i, requirements:object[], authoritative,complete:s[] | verifier_revision:s | companion v1, unique keys, exact supported set equality, full envelope required
Requirement / D → E | key,status:s, required_terms,depends_on:s[], high_risk:b, citations:{chunk_id,document_id,document_version,representation_id,binding:s,page_number:i?,start,end:i}[] | origin:ChunkOrigin | supported/missing/ambiguous/conflicting, supported requires terms and verified citations, no dependency cycles
AccessSnapshot / platform → B,C,D,E | tenant_id,user_id,policy_revision,grant_revision,expires_at:s, principals:s[] | classification:s | authenticated, scope every read, deny stale or unclassified external release
Fault / platform → all adapters | component,stage,code,request_id:s, retryable:b | safe_message:s, retry_after_ms:i | wrap native errors, redact, no raw exceptions or concealed IDs
RunContext / E → C,D,host | run_id,trace_id:s, attempt,remaining_ms:i | assessment_id:s, span_id:s | request_id = query_id = run_id for this query, trace distinct, positive counters
RunOutcome / E → host | run_id,status:s | answer:s, citations:object[], fault:Fault | proposed external projection, committed authorized answers only, no text on refusal

Use UTC RFC 3339 timestamps for events, expiry and as_of. Preserve calendar dates as YYYY-MM-DD. Keep original document version, representation, ACL revision, embedding revision and assessment revision distinct. Preserve protected text exactly for hashes and Unicode code-point intervals. Standardize safe logs on trace, request, attempt, component, stage, duration and code. Keep each native status enum. Map empty to absence, exhausted to bounded stop, error to classified failure, insufficient to potential refinement and conditional to refusal pending explicit policy. Do not combine configuration classes. Host validates shared budgets, model versions and policy snapshots, with secrets supplied out of band.

## Git conflict analysis

Main is ancestor of A, B, D and E. A is B’s merge base with A. All 82 A paths and both root files match. C is rooted at d5b56cb with no merge base against main or these branches. An ordinary merge would stop before file resolution. In isolated copies an empty-base git merge-file -p comparison between B and C produced one conflict per named path below. This confirms textual collisions under that simulation only. No branch merge was attempted.

Pair | Paths / classification | Textual risk | Semantic risk even if clean | Resolution and accountable owner
---|---|---|---|---
A/B | component_a/** inherited | none now | yes, version reuse | B preserve ancestry and handle replacement
A/C | README.md, .gitignore | same divergent root files as B/C | yes, unrelated roots | lead preserve shared root, import C docs separately
A/D | component_a/app/schemas vs component_d/contracts.py | none | yes, authority interpretation | D require registry
A/E | component_a/requirements.txt vs component_e/Dockerfile | none | yes, Python targets | lead isolate environments
B/C | README.md | confirmed simulation | yes, competing entry instructions | lead curate root and retain component docs
B/C | .gitignore | confirmed simulation | yes, excluded artifacts | lead reconcile rules and verify secrets excluded
B/C | tests/conftest.py | confirmed simulation | yes, fixture scope | B and C each relocate own fixtures, lead checks discovery
B/C | pyproject.toml vs pytest.ini, tests/ | no same-file conflict | yes, pytest precedence | lead choose one root runner and explicit test roots
B/D | contracts/schemas vs component_d/schemas | none | yes, competing provenance definitions | D consume B origin through registry
B/E | uv.lock vs component_e/optional.lock | none | yes, incompatible pins | lead separate lock domains
C/D | README.md, .gitignore and separate result models | divergent root as above | yes, D snapshot drift | lead reconcile roots once, D update decoder
C/E | same root files, c_retrieval vs component_e/retrieval.py | divergent root as above | yes, request limits | lead resolve history once, E align budgets
D/E | component_d/integration_contract.py vs component_e/assessment.py | none | yes, missing proof | D own support schema
Future root edits | pyproject.toml, README.md, CI, tests | potential only | yes, duplicated configuration | lead serialize root changes and recompute diff at new tips

B also adds Makefile, CLAUDE.md, docker-compose.yml, docs/component_b.md and evaluation/scripts. C brings TEAM_INTEGRATION.md, examples, mocks, evaluation and requirements files. E’s .github/workflows/component-e.yml is scoped to PRs and cannot certify the combined product. No other overlapping changed paths identified. Prefer a lead-approved selective C import preserving attribution, source hash and a file inventory, or explicitly design unrelated-history reconciliation. Review licensing and omissions first. Never overwrite root files wholesale.

## Environment decision

- A component_a/pyproject.toml requires ≥3.11,<3.12. requirements.txt pins Pydantic 2.14.4, pydantic-core 2.50.5, spaCy 3.8.21, Presidio analyzer 2.2.366, Pillow 13.0.0 and YARA-X 1.25. Provision Tesseract 5.3.4 and en_core_web_lg separately.
- B root pyproject.toml and uv.lock require Python ≥3.11, Pydantic ≥2, sentence-transformers, psycopg binary, pgvector and OpenTelemetry. Check pg_search and vector(384) against the test ParadeDB image 0.28.4-pg17. Hypothesis and testcontainers belong in development. component_b/a_schema.py manipulates sys.path for app.schemas while packaging component_b only. Test installed wheels outside the source root.
- C core targets ≥3.10 with optional FastAPI ≥0.110, uvicorn ≥0.29 and OTel API ≥1.24. Keep httpx ≥0.27, pytest and Hypothesis in tests. D uses StrEnum and Pydantic v2 without an independent manifest. E core uses Python ≥3.11 and SQLite. Optional Presidio, NeMo, ONNX, tokenizer and telemetry packages belong to a qualified runtime image.
- B/E locks share 37 normalized names. B vs E pins differ for numpy 2.5.5/2.4.6, regex 2026.12.23/2026.12.19, pygments 2.21.1/2.21.0 and httpcore2 plus httpx2 2.18.2/2.18.1. A’s directly comparable exact pins match B in three cases and E in five. This comparison does not resolve markers, wheels or transitives.
- A single environment remains unproven. Python 3.11 is the candidate intersection. Prefer isolated intake, B search and C/D/E query environments with an authenticated B transport if separated. Otherwise solve one reviewed lock for co-resident services and test installation, import, model loading and smoke queries in clean CI. B imports A, E dynamically imports C, C targets a KB abstraction, D accepts dictionaries. No direct circular package dependency identified. Keep orchestration imports in the host.

## Correction dependencies and assembly

```text
lead approves identity, policy, limits and history plan
  ├─ A descriptor → B generation + origin → C adapter ─┐
  ├─ C wire fixtures → D decoder + support contract ───┤→ E binding → host release test
  └─ platform identity + registry → B / D / E ─────────┘
```

Start D’s decoder and E’s negative tests in parallel with ingestion fixes. For later assembly take B with its A ancestry after confirming updated A fixes are included exactly once. Add D’s standalone contracts next, then C through the approved import, then E and the host. This stabilizes both sides of C before introducing its unrelated tree. Recheck ancestry if tips move.

## Roadmap · proposed only

Phase | Prerequisite | Work and exit gate
---|---|---
1 Architecture | five pinned tips | lead approves two entry points, trust boundaries, host owner and history plan
2 Contracts | approved architecture | producer and readers sign versioned fixtures, rejection cases and migration rules
3 P0 | fixtures frozen | each owner implements report blockers, demonstrates positive and refusal cases
4 P1 | blockers closed | prove recovery, budgets, tracing, packaging and lifecycle under failure
5 Regression | reproducible environments | all five suites green with versions, skips and logs recorded
6 Pairwise | regression evidence | genuine adjacent calls and negative wire fixtures pass, including mediated C–D
7 Prepare branches | reviewed pair results | lead rechecks tips, ancestry, import inventory, rollback points and ownership
8 Integrate | approved isolated integration line | assemble B including A, D, C, E and host, pause on conflicts and record each checkpoint
9 Resolve | recorded collisions | owners reconcile root files, fixture scopes, lock domains and schemas, rerun affected gates before continuing
10 End to end | clean assembled build | run matrix below with authenticated services, registry and real providers, record redacted traces
11 Final audit | end-to-end evidence | independent review confirms rollback, reproducibility, permission isolation, output quality and no unresolved P0/P1

## Verification plan and acceptance

Existing suites are indexed in owner reports. Add a lead-owned system suite with frozen clocks, two tenants, known protected sources and expected allowed spans. Run each case against the pinned build. Record inputs by fixture ID, expected/actual outcome, versions, timings and redacted trace. A mock-only success cannot satisfy a live gate.

1. Regression — run all discovered modules independently and again under unified discovery. Compare collection lists.
2. Pair contracts — validate positive and negative A/B, B/C, C/D, C/E and D/E payloads in both directions including reverse errors and acknowledgements.
3. Pair integration — actual ingest and activation, keyword/vector and hydration, C snapshot into D, E refinement and support binding with registry lookups.
4. Schemas — round-trip dates, nulls, Unicode, unknown major, unexpected fields, duplicate IDs and nonfinite scores.
5. Errors — scanner outage, B timeout, C error, D verifier failure and E sink denial retain distinct causes and leak no content.
6. Full flow — ingest PDF, DOCX, HTML, CSV and TXT, activate, query through authenticated HTTP and follow every citation to source.
7. Empty — reject blank intake/query, distinguish no hits from denied access internally without exposing hidden counts. Refuse missing support.
8. Malformed — invalid signature, spoofed identity headers, wrong tenant, corrupted locator and forged revision never authorize output.
9. Conflict — contradictory policies, stale authority and missing conditions force refinement or safe refusal.
10. Versions — duplicate unchanged input is idempotent, reprocessed same-version and new-version input replace safely. Withdrawal blocks replay.
11. Partial — failed pages, one failed search leg, truncated context and missing model never silently become complete evidence.
12. Recovery — interrupt staging and publication, restart, retry only eligible failures, verify one committed outcome and no double disclosure.
13. Limits — boundary queries, k, memory, concurrency, tokens and deadline exhaustion. Require agreed latency and cost budgets before release.
14. Determinism — repeat fixed snapshots and seeds, compare ranks, decisions, citations and replay. Evaluate live generation by support rather than byte equality.
15. Final output — check exact spans, row, units, scope, citation completeness, current grants and committed state. Require zero unauthorized releases across negative fixtures and successful authorized answers with validated evidence.

## Audit integrity

Inspected all five remote snapshots. Produced five owner handoffs, this blueprint and the register outside the checkout. Only isolated probes ran. No source, tests, configuration or component documentation changed. No branch creation, switch, reset, clean, commit, push, merge, rebase or cherry-pick. Existing work preserved. Future owners must repeat Git checks on moving tips.
