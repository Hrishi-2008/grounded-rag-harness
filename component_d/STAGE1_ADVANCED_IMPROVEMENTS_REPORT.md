# Stage 1 advanced improvements

## 1. Initial assessment

The existing validator already preserved original text, used version-aware
source identities, retained duplicate records, and bounded lexical comparisons.
The P0 pipeline propagated rejected evidence into decision completeness and
included selected parents in conflict analysis. These behaviors remain in place.

The baseline suite passed 216 tests with six legacy E-adapter warnings.

## 2. Problems identified

The validator lacked explicit collection, chunk and metadata size limits.
Retrieval values could be coerced from inappropriate types. Content fingerprints
and source identity were not separately exposed. Parent cycles were not reported.
Default similarity scoring tokenized candidates even when few pairs were used.

## 3. Algorithms evaluated

| Technique | Decision | Reason |
|---|---|---|
| SHA-256 | Implemented | Deterministic, inexpensive fingerprints with separate domains. |
| Exact source deduplication | Retained | Requires identical source identity and record contents. |
| Normalized-content hashing | Added for comparison | Useful for inspection, insufficient to establish citation identity. |
| Lexical Jaccard | Retained | Bounded detection-only signal; token sets are computed on demand. |
| SimHash | Deferred | Approximation and threshold tuning offer no demonstrated benefit here. |
| MinHash | Deferred | Additional shingling and hashing costs need corpus-scale justification. |
| LSH | Deferred | Index memory and missed-neighbor behavior require workload evaluation. |

## 4. Implementation

- Bound candidate count, total text, individual chunk size, identifier length,
  section and sub-query lists, and metadata nodes/string lengths. Reject a
  collection exceeding the total/count limits explicitly rather than truncating.
- Reject invalid numeric types and non-finite scores, out-of-range integers,
  malformed parent IDs and invalid Unicode. Preserve the existing unknown-version
  compatibility behavior. Optional malformed descriptive metadata remains
  degradable under the P0 policy; provenance remains material.
- Detect parent cycles within a document version and emit warnings. Missing
  parents may be resolved outside the current batch and are not rejected.
- Preserve original text, existing exact hashes and citation identities. Add
  fingerprints to validated candidates and reuse normalized comparison text.

## 5. Hashing and deduplication

Each new fingerprint is SHA-256 over an ASCII JSON array with a versioned domain
tag and compact separators. Array boundaries make concatenation unambiguous.

| Fingerprint | Inputs after domain tag |
|---|---|
| `raw_content` | Original text, including whitespace and line endings. |
| `normalized_content` | NFC text with CRLF/CR converted to LF and horizontal whitespace collapsed per line. Line boundaries and compatibility notation remain meaningful. |
| `document_identity` | Document ID. |
| `version_identity` | Document ID and version. |
| `chunk_identity` | Document ID, version and chunk ID. |

Identifiers are hashed as supplied after validation, without case folding or
Unicode normalization. The legacy `exact_hash` remains a document/version-scoped
raw-text fingerprint. Neither content hash authorizes deletion. Distinct chunk
IDs, versions, locations and parents remain distinct. Conflicting records with
the same source identity are rejected under the existing integrity policy.
Similarity flags never remove evidence. The separate NFKC comparison text can
fold technical notation, so it is not used for source identity or deduplication.

## 6. Resource behavior

Defaults allow 10,000 candidates, 200,000 characters per chunk, 10,000,000 total
text characters, 512 characters per identifier, 128 section parts and 256
sub-query IDs. Each metadata/provenance object is limited to 10,000 JSON nodes,
100,000 string characters and depth 32. These are configurable starting limits.
The pair budget remains `max_similarity_pairs` (default 1,000).

Validation and hashing are linear in bounded input size, with expected constant
time identity lookups. Parent-cycle traversal is linear in accepted references.
Similarity work is bounded by the configured number of pairs and the sizes of
their token sets. The scheduler visits pairs in input order and can miss later
similarities. The input objects already exist before Stage 1 runs, so upstream
transport limits remain necessary.

Synthetic measurements with `tracemalloc` enabled on the local Windows runtime
used 1,000 comparisons in each run.

| Candidates | Elapsed | Peak traced allocation | Pairs skipped |
|---:|---:|---:|---:|
| 1,000 | 1.844 s | 6.04 MiB | 498,500 |
| 5,000 | 9.116 s | 25.84 MiB | 12,496,500 |

Tracing adds overhead. These single-run measurements do not establish production
latency or memory limits for real documents.

## 7. Files and tests

- `config.py` adds validated resource limits.
- `stages/stage1_validation.py` adds fingerprints, bounds, numeric checks,
  parent-cycle warnings and lazy tokenization.
- `tests/test_stage1_advanced.py` adds deterministic and adversarial regressions.
- `STAGE1_ADVANCED_IMPROVEMENTS_REPORT.md` records this work.

Tests cover Unicode, whitespace and line endings, numeric and logical differences,
identity separation, parent cycles, malformed metadata, oversized inputs,
bounded comparisons, deterministic ordering and D-02 propagation. Seeded
standard-library generation is used because Hypothesis is not installed.

## 8. Verification

- Baseline full suite **216 passed**, six warnings.
- Focused Stage 1 and P0 suite **81 passed**.
- Final full suite **241 passed**, six legacy E-adapter warnings.
- **45** Python files compiled in memory and **20** production modules imported.
- Fingerprints, flags and warnings matched across two Python hash seeds.

Tests ran on a staged copy before publishing the changed files. Timing metrics
are intentionally variable and were excluded from the determinism comparison.

## 9. Compatibility

Stages 2–8 still receive the original `CandidateChunk` fields. Reranking sees
the same signals, selection sees parent IDs, authority sees provenance and
versions, conflict and coverage stages see original text, and packaging retains
citations. `ValidatedCandidate.fingerprints` is an additive Stage 1 field.
New limits and stricter numeric validation can reject previously accepted input;
the existing P0 completeness gate qualifies those decisions. A collection-wide
limit violation produces a processing error. No C or E wire schema changed.

## 10. Remaining limitations and recommendations

Evaluate limits and fingerprint overhead on representative corpora. Review OCR
quality and parent-cycle warnings with source owners. Unknown versions remain
accepted for legacy callers. Approximate similarity does not establish semantic
equivalence, and no production throughput or semantic recall claim is made.
Consider candidate indexing only if measured workloads justify it. Live C/E
integration and real model quality remain outside this verification.
