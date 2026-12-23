# Proposed Component C → D → E contract

**Proposal v1, awaiting C, D, E and architecture-owner approval.** No live
integration or shared contract approval has been established. See
[compatibility matrix](CONTRACT_COMPATIBILITY_MATRIX.md).

## Inspected implementation

The local remote-tracking snapshots were
`origin/feat/component-c-retrieval` at
`d5b56cb4a20d9b560838641619097f77c812615d` and
`origin/Component-E` at
`33c31eeace24c9ca42c2d4d434672430e468e0bf`.
No remote fetch or live service call was performed.

C defines `ResultItem` with chunk/document/version IDs and text as strings,
page and fused rank as integers, optional parent ID and vector/keyword scores,
section and subquery lists, and provenance and metadata dictionaries.
`RetrievalResultSet` contains query ID, original query, lowercase strategy
(`hybrid` or `keyword`), status, optional status reason, warnings, results
and optional `ErrorInfo` with code, message and retryability. Its
`to_dict()` uses dataclass conversion. C's contract module explicitly marks
several fields as proposals. C's `retrieve` returns one attempt and filters
seen chunk IDs during refinement. Its refinement plan uses attempt, missing
information and seen IDs. The first refinement widens the plan, the second
reformulates it, and the next rung is unavailable.

D's `EvidenceInput` contains request ID, query, candidates, upstream status,
reason, warnings, error and attempt information. `CandidateChunk` carries
source identity, version, text, page, parent, section, provenance, metadata
and retrieval signals. `EvidencePackage` separates processing status from
three evidence statuses and carries packed context, citation references,
missing information, conflicts, coverage, provenance, token usage, warnings,
score, reason and decision details.

E's controller defines `Retrieval(status, references)` and
`Assessment(status, reference, value, missing)` as frozen dataclasses.
Retrieval status is completed, empty, exhausted or error. Assessment status
accepts sufficient, insufficient or error. E's context has identity, request,
run, controls, attempt, seen references and missing information. Its controller
currently passes only the latest hits to the assessor, adds references to a
seen set, stops on empty/exhausted retrieval, and allows up to three retrieval
attempts. It has no full D package integration. The publication envelope has
schema version, outcome, answer segments, citations, limitations, next steps,
claim verification, disposition reason, trace ID and receipt ID. Its current
verification and publication implementation is a fixed color fixture.

### Field reference

C request fields are `request_id: str`, `trace_id: str`, `query: str`,
`identity: Identity | None`, `budget: Budget | None` and
`refinement: Refinement | None`. Refinement contains `attempt: int`,
`missing_information: tuple` and `seen_chunk_ids: frozenset`.
The result and item field types are enumerated in the C snapshot schema.
The snapshot's attempt is one-based and supplied by the orchestrator.

D's full package fields and types are enumerated in the assessment schema.
Its citations contain chunk, document and version IDs, optional page,
section path and authority level. ProcessingError contains code, message,
stage and retryable. Coverage, provenance, conflicts and decision details
are JSON objects or arrays whose current internal fields are retained.
Changes to their internal semantics require compatibility review.

E's Retrieval has status and `references: tuple[str, ...]`. Its Assessment
has status, `reference: str`, `value: str` and `missing: tuple[str, ...]`.
Context has identity, request, run, optional controls, integer attempt and
string tuples seen and missing. Publication Envelope has integer
schema_version, Outcome status, a tuple of Segment answer_segments, string
tuples citations, limitations and next_steps, claim_verification as string
pairs, disposition_reason_code, trace_id and receipt_id. Segment has
segment_id, text, claim_id and evidence_id strings. These are E output fields.

## Proposed wire contracts

The D-side models are in `integration_contract.py`. JSON Schemas are in
`schemas/`. They describe canonical wire fields and require the version.
The runtime decoder additionally checks status invariants and canonical
round-trip representation.

| Version | Purpose |
|---|---|
| `component-d.c-snapshot.v1` | D-side wrapper for the inspected C result and a one-based retrieval attempt number. The C result itself is not versioned by C. |
| `component-d.assessment.v1` | Full `EvidencePackage` plus a caller-assigned unique assessment ID. Retains all package fields. |
| `component-d.decision.v1` | E orchestration projection with processing and evidence status, error, citations, missing information, warnings, completeness and a context reference. |

The full assessment is the source of record. E resolves `context_ref` to
the assessment ID to obtain the exact packed context, coverage, conflicts,
provenance, token usage and decision details. E must retain the full envelope
for verification and publication. The projection is not a replacement for
claim-level verification. Citations retain document, version and chunk IDs
and location. Agree a stable encoding of this composite identity before
using E's string citation IDs. Assessment IDs must be unique per assessment
and stable during replay, with the request ID stable across attempts.

Processing `error` carries a structured error and no evidence status.
Processing `ok` carries sufficient, conditionally_sufficient or insufficient.
Conditional evidence remains distinct. The projection reports unknown
completeness as null. It does not authorize generation or publication.

Serialization uses UTF-8 JSON text with sorted keys and compact separators.
Tuples become JSON arrays. Non-JSON values, non-finite numbers, duplicate
keys, unsupported versions and unknown schema fields are rejected. Arbitrary
JSON values inside D's summary dictionaries are retained. The decoder
requires all canonical fields, including defaults. Future versions need
explicit decoders and reviewed migrations. Unknown versions fail closed at
the adapter boundary. Regenerate schemas with

    python -m component_d.export_contract_schemas component_d/schemas

Legacy adapters remain available. The legacy E projection emits a warning
about omitted fields and requires explicit lossy opt-in for processing errors,
conditional status, multiple citations or conflicts. It cannot express the
full contract. Avoid it for new integration.

## Retrieval ownership and refinement

E owns the bounded loop, attempt history, deadlines and accumulated pool.
C remains stateless. E stores each complete C snapshot, including errors,
then uses D's existing `accumulate_evidence` helper as a pure merge operation.
There is one accumulated pool per request. D assesses the entire pool after
each successful retrieval or after an explicit decision to assess retained
evidence following an empty/exhausted result. A retrieval error remains an
error. E decides whether to retry, stop or abstain using the retryable flag
and its own budget. D does not initiate retrieval.

The helper keys chunks by document ID, version and chunk ID. Identical
references merge subquery IDs and retain per-attempt scoring observations.
Different versions remain separate. Conflicting text, location, parent or
metadata for the same reference raises an error. The full C snapshots retain
all attempt-level details. Empty/exhausted attempts leave a nonempty pool
assessable and record `latest_retrieval_status` separately. A failed attempt
is not silently converted to a successful assessment. Older attempts and
different queries are rejected.

C currently excludes seen IDs using only chunk ID. Until owners guarantee
global immutable chunk IDs, that can hide a new document version or a
document-local collision. Agree composite seen references in a new C request
version or an equivalent global identity guarantee. Do not infer it from
the current schema. E must translate retrieval attempt 1 to no refinement,
attempt 2 to C refinement 1, and attempt 3 to C refinement 2. This mapping
requires joint agreement.

## Ownership and approval

C owners should confirm stable IDs, version semantics, complete result fields,
status/error meanings, and version-aware seen references. D owns validation,
assessment, full-package serialization and projection. E owners should
implement the accumulated pool, resolve full packages, map each decision
state explicitly and preserve all citations for claim verification. E owns
publication and final verification. The current fixture verifier cannot
publish arbitrary D evidence.

Joint approval is needed for version identifiers, required fields, identity
mapping, error and retry policy, status branching, citation encoding,
retention of attempt snapshots, and the compatibility/deprecation window.
Run live producer/consumer tests after those decisions. The local fixtures
exercise shapes and D behavior only.
