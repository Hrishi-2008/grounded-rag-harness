# Stage 1 input validation improvement report

## Scope and baseline

Component D on `Component-D`, baseline `60ce350`. The earlier audit identified
distinct citation identities being collapsed (D-04) and rejected evidence not
explicitly gating full sufficiency (D-02). No standalone
`COMPONENT_D_IMPROVEMENT_AUDIT.md` was present in the checkout; the earlier
audit report supplied in the conversation was used. This change addresses
Stage 1 only. D-02's final-decision gate remains a separate follow-up.

## Changes

- Deduplicate only repeated document/version/chunk references with identical
  source text, location, parent, metadata and provenance. Distinct chunk IDs
  remain distinct even when their text is identical. Repeated observations retain
  the duplicate record and union their sub-query associations.
- Reject all conflicting observations of the same source identity rather than
  choosing an arbitrary record. Reject explicit identity disagreements in
  metadata/provenance, non-JSON or non-finite metadata, cyclic/deep metadata,
  invalid Unicode, embedded nulls and malformed identifiers.
- Preserve original text. NFKC remains a comparison-only transformation.
  Hashes use an unambiguous encoding and raw text. Replacement characters and
  unexpected controls produce warnings without rewriting the source. Missing
  provenance, metadata and unknown versions remain visible as warnings.
- Retain bounded lexical Jaccard detection and injected scorers. Precompute
  token sets for the default scorer and include document IDs in similarity
  flags. Similarity never removes evidence.

## Technique evaluation

| Technique | Decision | Cost and limitation |
|---|---|---|
| Content hashing | Retained for traceable fingerprints | Linear in text length; source identity and record checks govern deduplication. |
| Structural and metadata checks | Added | Linear in input and metadata size, with bounded nesting. |
| Lexical Jaccard | Retained, tokenization reused | Pair evaluations capped by `max_similarity_pairs`; lexical overlap does not prove semantic equivalence. |
| SimHash | Deferred | Compact approximate fingerprints could help larger collections, but introduce collision and threshold tuning costs. |
| MinHash | Deferred | Useful for large shingle sets, with multiple hash passes and approximation costs. |
| Locality-sensitive hashing | Deferred | Candidate indexing adds memory, tuning and recall trade-offs. Measure current workloads first. |

## Verification

Added regression cases for identity conflicts, version separation, provenance
disagreement, malformed metadata, corrupted text and bounded large pools.
Seeded generative tests check Unicode normalization idempotence, original text
preservation and version separation. These use the standard library because
Hypothesis was unavailable in the existing environment. Existing duplicate
tests were updated to use repeated identical source references; new tests
explicitly require distinct references to survive.

The complete Component D suite passed in the staged copy with **207 passed**
and six existing legacy E-adapter warnings. No external models were run.

## Remaining limitations

Unknown document versions are accepted for legacy compatibility and warned.
Stage 1 does not itself prevent a sufficient final decision after rejected
records. The pipeline must propagate validation incompleteness to Stage 8 to
close D-02. Duplicate records retain original observations in Stage 1 output;
the final package does not currently expose the complete duplicate trace.
Similarity scheduling remains input-order bounded and may miss later pairs.
Real corpus throughput and OCR error rates remain unmeasured.
