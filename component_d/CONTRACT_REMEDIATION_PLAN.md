# Contract remediation plan

## Scope and decision

Planning only. No implementation changes are authorized by this plan. The inspected D working tree is on Component-D at d10f3f7c5bcab3f8c4bddc019a218f3f05548e38, ahead of its cached origin by one commit. Existing uncommitted D changes are preserved. C and E were inspected at the previously verified advertised commits 5c4755a9944e3846a904a0381bbac1ae04f11262 and a2425d6d3df1ad1c27631f36ed4e8d88e1633d63 using the existing isolated Git fixture. These are snapshots, and current remote freshness was not rechecked in this planning pass.

Readiness remains NOT READY for controlled integration until the boundary contracts and trusted evidence-map production are agreed and tested. Do not relax D's sufficiency gates to obtain a passing integration.

## Revalidated blockers

| Blocker | Source and mismatch | Consequence | Executable evidence |
|---|---|---|---|
| Strict snapshot | C c_retrieval/models.py ResultItem and RetrievalResultSet.to_dict() emit block_id and location, including nulls, and allow page_number=None. D integration_contract.py CResultItem uses extra=forbid and page_number:int. RetrievalSnapshot nests CRetrievalResult. | Actual C dictionaries fail validation before conversion. | Prior isolated C MockKB → CRetrievalResult check produced extra_forbidden and int_type for a non-paginated record. Removing the fields allowed paginated records to validate. No new test run in this planning pass. |
| Location loss | D adapters.py from_component_c_dict constructs CandidateChunk without block_id/location. The raw path assess_component_c → stage1_validation._parse_single_candidate also lacks these fields. contracts.py CandidateChunk and CitationRef have no dedicated fields. stage7_context.pack_context constructs CitationRef from page and section only; stage8_packaging returns those citations. | Non-PDF positions disappear, and even PDF block precision is lost. The input provenance dict alone does not guarantee preservation. | Prior direct-adapter check found neither field in the candidate dump. Source inspection confirms both paths. |
| E map | E component_e/assessment.py EvidenceMap.bind and MappedAssessor require a run/attempt/question-bound Package with supported requirements, authoritative and complete key sets, and bound citations with representation IDs. D contracts.py EvidencePackage and integration_contract.py AssessmentEnvelope/DecisionProjection carry coverage and citations, but no E Package or trusted attestations. | E adapt_assessment returns insufficient without a Package; MappedAssessor rejects a sufficient envelope without a map. | Prior isolated actual E adapt_assessment check returned insufficient for both the D result and a synthetic sufficient package without a map. Full trusted-map acceptance has not been demonstrated. |

## C → D architecture

Compare three options

- Expanding the existing snapshot in place is small but changes the canonical representation and schema of v1, which its decoder checks. Avoid silently changing v1.
- A versioned C-to-D adapter with a v2 snapshot explicitly represents actual C fields and translates into D. This is the recommended smallest robust boundary.
- A separate second internal evidence hierarchy would duplicate CandidateChunk and increase migration cost. Extend the existing internal model with a small typed optional source-location record instead.

Propose component-d.c-snapshot.v2 with the same envelope and one-based attempt convention as v1, a distinct strict item schema and explicit version dispatch. Continue accepting and emitting canonical v1 for existing callers. Keep legacy direct APIs and default optional fields compatible. A v2-to-v1 conversion must explicitly refuse meaningful location loss unless the caller opts into a documented legacy projection. Preserve existing C query_id as request_id, original_query verbatim, lowercase strategy, status, reason, warnings and structured error. Retain the raw attempt outcome in the orchestration record because the current D package does not distinguish empty from exhausted.

| C field | Proposed D handling |
|---|---|
| query_id, original_query | Required nonblank strings; map to request_id and original_query. Reject mismatches across attempts. |
| retrieval_strategy, status | Required enumerated lowercase values. Preserve completed, empty, exhausted, error separately. Require structured error for error and reject inconsistent result/status combinations in v2. |
| status_reason, warnings, error | Preserve nullable reason, ordered string warnings and code/message/retryable; map error stage to component_c. |
| chunk_id, document_id, document_version, text | Required nonblank strings for v2; preserve original text and exact identifiers. Legacy unknown version remains explicitly unknown and cannot establish authoritative version identity. |
| page_number | Nullable positive integer; reject bool and invalid values. Do not substitute a page number. |
| block_id, location | Optional nullable fields, preserving C's kind/start/end/ref shape and any agreed extensions. Validate kind and coordinates independently, including HTML ref and one-based ranges. |
| parent_id, section_path | Nullable parent ID and ordered string headings. Resolve parent only within document/version. |
| sub_query_ids, vector_score, keyword_score, fused_rank | Preserve ordered IDs, nullable finite scores and positive 1-based rank in RetrievalSignals. Raw scores remain separate; rank is not a score. |
| provenance, metadata | Preserve JSON objects and provenance identity. Omit malformed optional descriptive metadata only with a warning; reject conflicting identity or malformed required provenance. |

Keep required-field and identity checks strict, including finite numeric values. Treat unsupported location kinds or contradictory coordinates as a material location defect. Retain the raw value in a bounded diagnostic record where appropriate, mark evidence unusable for location-dependent citation and block unqualified sufficiency when material. Missing optional fields can remain absent with a traceable limitation. Do not fabricate identifiers. Agree with owners which source formats require coordinates before declaring a citation complete. Invalid envelope fields fail explicitly; malformed individual evidence continues through Stage 1 rejection/completeness handling.

## Location lifecycle

Add optional typed source_location to CandidateChunk and CitationRef in contracts.py, containing block_id and the validated location structure. Keep it independent of declared provenance while preserving source provenance unchanged. Both adapters and the raw Stage 1 parser must populate it. Round-trip parent records through the same validation; never copy a child's location onto a parent. Stage 2/3 model copies, deduplication and source-record equality checks must retain it. Stage 4 verifies source identity against the registry where supported. Stage 7 builds citations from the original chunk's location, keeping source offsets separate from block coordinates. Stage 8 includes rich citations in the full package and context trace; a versioned output schema and decision projection must retain them. Render non-page anchors using their real kind/ref/range. Recheck original source text after compression and do not treat packed offsets as source offsets.

Stage 7 currently uses str.find to derive offsets for spans; repeated text can make that ambiguous. For E binding, carry verified original offsets or require a unique exact match, otherwise withhold the span. Abstractive text cannot be used as a verbatim citation. The source registry must supply canonical full text and representation identity.

## D → E evidence map

E's actual types are in component_e/assessment.py, grounding.py and sources.py at the inspected E snapshot.

- EvidenceMap(request_id: str, attempt: int, question: str, package: Package, authoritative: frozenset[str], complete: frozenset[str]).
- Package(revision: str, requirements: tuple[Requirement, ...]). Requirement has key, status (supported/missing/ambiguous/conflicting), citations, synthesize, high_risk, depends_on, required_terms and descriptive_ocr. Flags and terms require approved semantics.
- Citation has chunk/document/version/page, full source digest, start/end Unicode code-point offsets, source_type, anchors, representation_id, binding and optional source/policy fields. Use the canonical Source.citation(start,end) from the trusted E-side source record or an agreed equivalent producer. E checks matching revision and citation identity set; it also requires nonempty bindings and representation IDs for supported requirements.

D has requirement IDs, coverage cells with versioned chunk identities and quotes, conflict findings, context traces, rejection counts and incompleteness. It lacks a guaranteed canonical representation, E source binding, authoritative/complete attestations, approved requirement terms and a trusted determination of full contextual scope. D's heuristic scores or a lexical match cannot supply those facts. Source.citation's binding is derived from the canonical source record, not a hash D should invent from a snippet.

Recommend a dedicated D-side map builder after Stage 8, consuming the full assessment, explicit approved requirement plan and trusted source/attestation interface. Keep Stage 8 responsible for assessment decisions. Bind assessment_id to Package.revision and use the exact run, attempt and question from orchestration. For supported requirements map verified coverage quotes to exact source spans and rich citations; reconcile all citations with the D envelope's identity set. E rejects duplicate D citation identities and compares chunk/document/version/page sets, so define one D citation per composite source identity and agree how multiple spans within it are represented. Validate actual source text and source binding before emitting a map. Require explicit authoritative and complete attestations from approved policy/review, and terms/dependencies from the approved requirement plan. Do not set those flags solely because D returned sufficient.

Return the unchanged full assessment plus an optional map/sidecar. For missing, conflicting, ambiguous, conditional, rejected or incomplete evidence preserve full findings and return no sufficient map. E maps conditional to insufficient and rejects sufficient without a map. Processing errors remain structured errors and must not be passed to E's successful adapt_assessment path. Expose mapping failure as a distinct diagnostic, never fabricate support. E's compact legacy Assessment loses rich detail; retain the versioned envelope as source of record. If the trusted source or attestations are unavailable, integration stays conditional or insufficient.

## Identity and version rules

Use (document_id, document_version, chunk_id) as the chunk identity, preserving exact values. Source location is a separate record within the chunk; include block_id and the typed location when identifying a citation, plus representation identity and verified start/end for an E span. Use structured tuples or canonical serialization, never ambiguous concatenation. Repeated identical identities with conflicting text, location or provenance must be rejected or explicitly quarantined; different versions and unrelated blocks must remain distinct. Unknown versions cannot safely distinguish revisions. Parent references resolve within the child's document/version, with exact parent ID validation and cycle limits.

C currently fuses and tracks seen IDs by chunk_id alone. D cannot recover collisions discarded by C/B. Require globally immutable chunk IDs across versions and documents or a future coordinated composite-ID contract in C/B/E. This is an external dependency, not a D-only fix. E's current retrieval reference tuple is also chunk-ID-only. Do not change those components in this task.

## Contract versions and compatibility

- Input: retain component-d.c-snapshot.v1 unchanged. Introduce component-d.c-snapshot.v2 with nullable page and explicit source coordinates. Validate unknown versions before parsing; no silent downgrade. Accept raw C via the existing adapter with an explicit v2 normalization path.
- Internal: add optional source-location fields to CandidateChunk and CitationRef with backwards-compatible defaults. Document this as internal model revision 2; no new required field for legacy callers. Check model_copy and JSON round trips.
- Output: component-d.assessment.v2 and component-d.decision.v2 carry rich citations and explicit source outcome/limitations. Preserve v1 serialization through separate v1 wire projections so its canonical decoder remains valid. Publish a separately versioned component-d.evidence-map.v1 sidecar only after E owner agreement. E's inspected adapter currently accepts assessment.v1; agree a bridge or coordinated E update before enabling v2. Never label a v2 payload as v1.
- Add schema snapshots and canonical round-trip tests per version, explicit unknown-field rejection at wire boundaries, and compatibility tests for old callers. Optional descriptive metadata repair occurs after boundary validation under a documented policy.

## Test plan

Use actual C dataclasses and retrieve with an isolated synthetic MockKB; import pinned C/E fixtures without modifying their repositories. Keep fixture files isolated and disable bytecode/cache writes where needed.

1. Actual completed C output with PDF and non-PDF positions, null fields, sections, scores and multiple documents. Assert v2 round-trip and exact source coordinates in D citations; assert v1 continues to decode its original canonical fixtures.
2. Reject missing required identity/text, bool/negative page, nonfinite score, invalid location ranges/kinds and unsupported versions. Verify malformed optional descriptive metadata is reported and useful evidence survives. Verify identity mismatch remains material.
3. Exercise same chunk IDs across documents/versions, repeated blocks, conflicting records, version-aware parents, absent parent and cycles. Verify source and citation identities, not just counts. Separately demonstrate C-side loss for colliding IDs.
4. Test empty, exhausted and structured error with preserved reason, warnings and retryability. Ensure rejected evidence, skipped analysis, material conflict and context loss cannot yield unqualified sufficient.
5. Test E's real adapt_assessment and MappedAssessor with a trusted synthetic source fixture, matching run/attempt/question/revision and exact bound spans. Include stale IDs, missing bindings, wrong text/offsets, repeated quotes, unknown authority, incomplete scope and multiple citations. Assert fail-closed behavior and exact citation resolution. Test legacy compact conversion with explicit loss opt-in.
6. Run D's full regression suite and compilation/import checks after implementation. Run isolated C/D/E contract tests with pinned versions. Live B, real source registry and approved semantic providers require separate team validation.

## Prioritized implementation sequence

| Priority / task | Likely files | Dependencies and regression risk | Acceptance |
|---|---|---|---|
| P0: v2 boundary and identity | integration_contract.py, adapters.py, contracts.py, stages/stage1_validation.py, schemas/ | Agree C fields and global identity policy. Risk to strict v1 canonical decoding. | Real C output accepted through v2; v1 unchanged; malformed required fields rejected. |
| P0: location through packaging | contracts.py, stages/evidence_models.py, stage3_selection.py, stage7_context.py, stage8_packaging.py, pipeline.py | Agree location semantics and source registry. Risk of losing coordinates in copies or deduplication. | Exact block/location survives all stages and parent expansion; no invented positions. |
| P0: trusted map builder | new component_d/evidence_map.py, integration_contract.py, pipeline.py | E owner approves sidecar, canonical Source resolver and attestation policy. High risk of false sufficiency if inferred. | E's actual mapper accepts only a fully bound fixture; absent evidence or attestations fail closed. |
| P1: status and output compatibility | integration_contract.py, adapters.py, schemas/, D tests | Coordinate E v2 adoption and attempt ownership. Risk of status loss and consumer breakage. | Empty/exhausted/error preserved; v1 fixtures unchanged; v2 explicitly versioned. |
| P1: contract regression matrix | component_d/tests/ | Pinned actual C/E sources and trusted fixture. Risk of mock drift. | All planned boundary cases run and full D suite passes. |
| P2: richer evaluation and operational tooling | component_d evaluation scripts and documentation | Approved providers and labelled data. Risk of overclaiming model quality. | Report measured results and unresolved limitations without changing gates. |

## Release gate

Require owner approval of the versioned contracts and identity policy, executable real-contract tests, no lost source coordinates, successful v1 regression tests, and E acceptance of an independently bound complete map. Confirm fail-closed behavior for incomplete and rejected evidence. Until these hold, retain NOT READY. No code changes or integration steps are performed by this plan.

