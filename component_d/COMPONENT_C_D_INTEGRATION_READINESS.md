# Component C–D integration readiness

**Decision — NOT READY: critical contract incompatibilities.** Direct in-process conversion works for the tested C output, but the proposed strict snapshot rejects actual C records and the direct adapter drops block/location coordinates. E requires an explicit evidence map for a sufficient result. These are boundary issues requiring owner agreement before controlled integration.

## Repository and scope

Repository `C:\copied\Projects\grounded-rag-harness`, branch `Component-D`, HEAD `d10f3f7c5bcab3f8c4bddc019a218f3f05548e38`. Ahead of its cached origin by one commit. Eight tracked D files modified plus untracked D reports, benchmarks, runtime and tests. No staged changes were reported by the cached diff. No C or E files appeared in status. The existing working tree is the source of D behavior in this review.

The requested `origin/feat/component-c-retrieval` is a cached reference at `d5b56cb4a20d9b560838641619097f77c812615d`. A read-only remote lookup advertised `refs/heads/component_C` at `5c4755a9944e3846a904a0381bbac1ae04f11262`, with no branch under the requested name. E was advertised at `a2425d6d3df1ad1c27631f36ed4e8d88e1633d63`. The current C and E objects were absent in the working repository, so a temporary isolated bare Git fixture was used to retrieve those objects without writing refs or FETCH_HEAD in the working repository. Cached C was not treated as current. No ancestry claim is made.

No branch switch, branch creation, commit, push, merge, rebase or cherry-pick was performed in the working repository. No integration or production configuration was executed. The report is the only intended working-tree addition. No dependencies were installed.

## C output and behavior

At the advertised C commit, `c_retrieval.models.RetrievalResultSet` is a dataclass with required query_id, original_query, retrieval_strategy and status, optional status_reason, warnings, results and error defaults. `to_dict()` uses dataclasses.asdict. ResultItem has chunk_id, document_id, document_version, text, page_number (int or None), parent_id (str or None), section_path and sub_query_ids lists, nullable vector_score and keyword_score, 1-based fused_rank, provenance and metadata dictionaries, and nullable block_id and location. ErrorInfo contains code, message and retryable. query_id is the request's request_id, not a subquery ID. Strategy is lowercase hybrid or keyword. Extended fields are explicitly proposals pending joint approval in C's contract module.

`retrieve` returns completed with results, empty with no results, exhausted with a refinement reason, or error with structured failure. Refinement can stop for deadline, attempt limit, unavailable rung or no new evidence. Search degradation warnings can coexist with completed results. The C pipeline catches the documented backend and retrieval exceptions. Search has keyword and vector channels. Fusion uses reciprocal ranks and deterministic score/best-rank/chunk-ID ties, followed by round-robin merging across subqueries in plan order. Duplicate chunk IDs are merged and subquery IDs accumulated. Output fused_rank reflects the final order, not the numeric RRF score. Raw keyword and vector scores have different scales and may be null.

C keys fusion, fetch and refinement seen IDs by chunk_id alone. MockKB also keys chunks by chunk_id. This does not establish globally unique IDs across document versions. A synthetic same-ID two-version MockKB retained only v2. Optional latest_version_only filters superseded and lower versions among fetched records, using numeric vN order when applicable. It cannot recover records already collapsed upstream. Parent IDs are exposed only when the parent is visible to C, and are references, not embedded parent content. C may return a parent only if it independently ranks or another lookup supplies it.

## D processing

`assess_component_c` accepts a C object with to_dict or a dict, extracts envelope fields and passes raw candidates to `assess`. Invalid envelopes can raise before assessment. `from_component_c_dict` is a separate strict per-item conversion path that can raise on one malformed record. `accumulate_evidence` merges attempts by document/version/chunk, preserves scoring observations and rejects conflicting repeated source records. It requires matching request/query and permission scope. It does not restore evidence C already removed.

D's Pydantic CandidateChunk requires chunk_id, document_id and text; document_version defaults to unknown, page and parent default to None, section_path to an empty tuple, provenance and metadata to empty dictionaries, signals to an empty RetrievalSignals, and attempt to zero. Stage 1 performs further validation, identity-scoped deduplication and bounded similarity flagging. Material rejection marks validation incomplete; malformed optional descriptive metadata may be omitted with a warning. Identity disagreements are rejected. Original text is retained internally. The direct adapter and models currently omit block_id and location.

Stage 2 reranks validated evidence. Default scoring uses a lexical baseline and upstream rank weighting; vector and keyword weights default to zero. Optional normalized weighting or rank fusion must be deliberately configured. Stage 3 selects evidence and can expand parents with an explicit resolver; the default does not expand parents. It checks document/version/parent identity and includes expanded evidence in conflict analysis. Stage 4 checks declared provenance against an optional version-keyed registry, authority policy and explicit temporal reference. Stage 5 extracts and compares claims within a bounded schedule and reports conflicts and skipped analysis. Stage 6 assesses query requirements, using a supplied support verifier for verified support. Stage 7 packs context with token limits and citations. Stage 8 packages evidence with hard gates, completeness and limitations. Processing errors are distinct from evidence sufficiency. Full output includes context, citations, conflicts, coverage, provenance, token usage, warnings and decision details.

An upstream error becomes a processing error with the structured code/message/retryability. Empty and exhausted inputs remain distinguishable in EvidenceInput but the final EvidencePackage does not expose upstream_status or status_reason as dedicated fields; do not infer which occurred from insufficient alone. Unknown upstream statuses fail processing. An empty query fails input validation. Stage 1 rejection can prevent unqualified sufficiency while retaining valid evidence. Missing optional metadata alone need not reject the record.

## Field mapping

| C field / meaning | D target / meaning | Compatibility | Required transformation and risk |
|---|---|---|---|
| query_id str, request identity | request_id str | Exact | Copy and correlate with the orchestrator run. Mixing runs combines unrelated evidence. |
| original_query str | original_query str | Exact | Preserve verbatim across attempts. Do not substitute a reformulated subquery. |
| retrieval_strategy lowercase str | RetrievalSignals.retrieval_strategy | Convertible | Direct raw path supplies it; typed legacy conversion also supplies it per candidate. Keep strategy distinct from score. |
| status literal | upstream_status str | Convertible | Preserve all four values. D package alone does not retain empty/exhausted distinction. |
| status_reason nullable str | upstream_status_reason | Exact | Preserve on input and separately in orchestration records. |
| warnings list[str] | upstream_warnings tuple[str] | Convertible | Preserve entries; degraded retrieval is not full-channel success. |
| error optional ErrorInfo | ProcessingError | Convertible | Copy code, message, retryable and set stage component_c. An error must never become insufficient evidence. |
| results list[ResultItem] | candidates tuple[CandidateChunk] or raw_candidates | Convertible | Validate records individually where appropriate. Strict snapshot is currently incompatible with unmodified C records. |
| chunk_id str | chunk_id str | Exact | Pair with document and version throughout. Alone may collide. |
| document_id str | document_id str | Exact | Copy; do not substitute chunk ID. |
| document_version str | document_version str | Exact | Copy. Missing becomes unknown in legacy conversion and is not a verified version. |
| text str | text str | Exact | Preserve original text. Do not normalize source text for citation. |
| page_number int or None | page_number int or None | Exact direct, incompatible snapshot | Permit None in snapshot. Never invent page 1. |
| block_id str or None | No dedicated D field | Missing | Negotiate a lossless location carrier and citation propagation. Direct conversion drops it. |
| location dict or None | No dedicated D field | Missing | Preserve kind/start/end/ref through output; page alone cannot locate non-PDF evidence. |
| parent_id str or None | parent_id | Exact | Resolve only within document/version; None may mean unavailable. A reference is not parent text. |
| section_path list[str] | section_path tuple[str] | Convertible | Copy ordered headings. |
| sub_query_ids list[str] | signals.sub_query_ids tuple | Convertible | Preserve IDs; these are retrieval labels, not verified query coverage. |
| vector_score nullable float | signals.vector_score | Exact | Preserve null and scale; establish cosine range if weighted mode uses it. |
| keyword_score nullable float | signals.keyword_score | Exact | Preserve raw score; do not sum raw channels. |
| fused_rank int | signals.fused_rank | Exact | Preserve 1-based order. This is not the RRF score. |
| provenance dict | provenance dict | Convertible | Copy declared data; a trusted source registry is separately required for registered authority. |
| metadata dict | metadata dict | Convertible | Retain valid fields, distinguish optional malformed metadata from identity disagreement. |
| no effective date field | SourceRecord effective_from / expires_on | Missing | Obtain version-specific trusted registry dates or explicitly verified source text. Do not infer from rank or version. |
| refinement attempt / seen IDs supplied in request | attempt, seen_chunk_ids | Convertible | Agree 0-based vs 1-based boundary conventions and composite identities. |
| C full result | RetrievalSnapshot.result | Incompatible | Strict CResultItem forbids block_id/location and requires integer page_number. Correct schema and regenerate before using snapshots. |

## Risk and priority

**P0** — strict snapshot rejects real C records even when the optional values are null, because C's dataclass emits those keys. The direct path loses block/location coordinates, including non-PDF positions. Agree and test a lossless wire schema. E's sufficient path needs an authoritative, complete per-requirement EvidenceMap with exact span bindings; D v1 does not create this map. E's adapter returns insufficient without a package, and MappedAssessor rejects a sufficient result without a map.

**P1** — ID-only C fusion, fetch, and refinement may collapse distinct versions before D sees them. Require globally immutable chunk IDs or a coordinated composite identity contract. E's retrieval wrapper also uses string chunk references. Confirm trusted registry population and effective-date policy; C's provenance dictionary is not authority verification. Carry C status reason, warnings and error details through orchestration; the inspected E retrieval wrapper returns only status for non-completed results, losing those details. Preserve attempts and make refinement stop/accumulation ownership explicit. Parent expansion needs a version-aware resolver and independently supplied parent content.

**P2** — align score weighting and missing-channel policy, including degraded search, with measured evaluation. Carry OCR extraction warnings and masked placeholders without treating them as missing text or inventing values. Establish a stable composite citation encoding for E and preserve rich citations and source positions. Test numeric, temporal and contradictory evidence with the actual configured providers; deterministic literal comparisons are limited.

## Isolated verification

Executed with the current D working tree and actual C/E source from the advertised commits in the temporary fixture. The KB and evidence content were synthetic. No live B, model, registry, E publication or external service was used.

| Case | Observed |
|---|---|
| Actual C MockKB, three chunks including parent/child and non-PDF | completed; direct conversion retained IDs, versions, page and parent; D returned ok/insufficient. |
| Strict snapshot of that output | Rejected extra block_id/location on every result and null page_number on non-PDF. Removing the extra fields allowed paginated records to validate, demonstrating the mismatch. |
| Empty / exhausted / backend failure | C returned empty / exhausted (attempt_limit) / error. D returned ok/insufficient for the first two, and error with backend_failure for the third. |
| Same chunk ID in two versions | MockKB returned only v2. This tests the mock's keying, not a production B index. |
| Malformed optional metadata | D returned ok with degraded validation and an omission warning. |
| Missing provenance | D retained the record, warned and returned insufficient in this case. |
| Synthetic conflicting numeric versions through C dataclasses | D returned one conflict and retained both versioned citations and upstream warning. This does not establish general contradiction recall. |
| Structured timeout | D preserved code, message and retryable. |
| E adapt_assessment on actual D envelope | Returned insufficient. A sufficient package without an evidence map was also mapped to insufficient. No complete trusted map or publication was exercised. |

No full D suite was run in this audit. Previous baseline counts are not new verification. No live integration was performed.

## Architecture recommendation

Prefer a thin boundary translation layer backed by a jointly owned, versioned contract. Direct adapter integration is simple and already works for basic objects, but cannot preserve all coordinates today. A shared versioned contract makes identity, statuses and location semantics explicit, with higher coordination cost. A thin adapter keeps C/D internal models independent while validating the agreed contract and preserving unknown or unsupported data explicitly.

C/B own immutable searchable identity, source coordinates and retrieval ranking; the platform/team owns authoritative source records and policy. The boundary owns wire validation, composite identity normalization and error translation. D owns evidence validation, version-aware assessment, bounded analysis and complete citations. E owns attempt budgets, accumulated snapshots, final generation/abstention and publication verification. Keep legacy adapters available with explicit loss warnings; do not silently downgrade a rich package. Carry the full D assessment and trusted evidence map alongside the orchestration projection.

## Staged plan — proposed only

1. Agree on C/E/D contracts for identity, nullable pages, block/location, status, attempts, evidence maps and temporal registry ownership.
2. Update only the agreed adapter and versioned schema after owner approval. Reject conflicting source records and preserve all versions and locations.
3. Add contract tests using actual C dataclasses and E consumers, including missing/invalid metadata, failures, duplicate IDs, parent mismatch, numerical/temporal contradictions and OCR.
4. Run isolated integration tests with the actual B index, trusted source registry and approved verifier. Check status and completeness through E.
5. Prepare an integration branch only after explicit authorization.
6. Integrate after team approval and verify rollback and contract compatibility.

No stage above was implemented in this audit.

## Inspection and command ledger

Commands were read-only against the working repository except the requested report write. PowerShell variables below refer to the repository ($p), temporary bare fixture ($g), and advertised C/E commit hashes ($c/$e). Output was filtered where noted. Inline Python checks ran with -B to avoid bytecode writes.

- `git -C $p --no-optional-locks status --short --branch`, `git -C $p branch -avv`, `git -C $p rev-parse HEAD`, `Get-ChildItem -LiteralPath $p -Name`.
- `git -C $p ls-tree -r --name-only origin/feat/component-c-retrieval`, same for origin/Component-E with Select-String, and recursive Get-ChildItem of component_d excluding caches.
- `git -C $p ls-remote --heads origin refs/heads/feat/component-c-retrieval` and `git -C $p ls-remote --heads origin`. First sandboxed lookup failed DNS; read-only escalated lookup succeeded.
- `git -C $p cat-file -t <C or E hash>`, `git -C $p log -1 --format='%H %s' origin/feat/component-c-retrieval`, `git -C $p --no-optional-locks diff --stat` and `diff --cached --stat`.
- `New-Item -ItemType Directory -Path $fixture`, `git init --bare $fixture`, `git -C $p remote get-url origin`, `git --git-dir=$fixture fetch --no-tags --no-write-fetch-head $url $c $e`, `git --git-dir=$fixture cat-file -t <hash>`. Fixture path `$env:TEMP\rag-cd-audit-b2b3bcfb-ebc9-462e-bca6-7e4e07e0c8b7`.
- `git --git-dir=$g ls-tree -r --name-only $c` and same for $e with component_e filters. `git --git-dir=$g show ${c}:<path>` inspected C models, contract, assembly, errors, pipeline, fusion, refinement, search, kb, examples/controller_loop.py, tests/test_cross_component_contracts.py and TEAM_INTEGRATION.md. Some long output was truncated.
- `git --git-dir=$g show ${e}:<path>` inspected component_e/contracts.py, controller.py, sources.py, assessment.py, retrieval.py and SOURCE_COMPATIBILITY.md. The first three were filtered to relevant definitions. A missing path lookup was suppressed.
- `Get-Content -LiteralPath <path>` inspected D adapters.py, contracts.py, integration_contract.py, pipeline.py, config.py, stages/evidence_models.py, all eight stage files, schemas/RetrievalSnapshot.json, tests/test_integration_contract_v1.py, README.md, COMPONENT_INTEGRATION_CONTRACT.md and CONTRACT_COMPATIBILITY_MATRIX.md. Several stage inspections used Select-String for definitions or relevant fields and the pipeline was inspected with a tail view.
- `python.exe -B -`, with PowerShell here-strings and RAG_AUDIT_GIT/RAG_AUDIT_REPO environment variables. First script used subprocess git archive for c_retrieval and tarfile to extract into the fixture. Second imported actual C MockKB, retrieve, D adapters, pipeline and strict model for status, identity, metadata and location checks. Third extracted component_e and exercised adapt_assessment. Fourth exercised numeric conflicts, warning and error propagation, and strict snapshot validation after removing location fields. All scripts exited successfully.
- Temporary source files exist only under the isolated fixture's fixture directory; no test file was added to C or E. The fixture is retained for reproducibility.

The command ledger records the commands and their purposes. Inline Python bodies were executed in the session and are not stored as repository files.

