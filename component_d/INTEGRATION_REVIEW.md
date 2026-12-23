# Integration review

## Component C

`assess_component_c` accepts a dictionary or a result exposing `to_dict()`.
It validates the envelope and delegates individual records to Stage 1. An
explicit `original_query` can supply the query when the upstream field is
absent. Error status without an error object becomes a processing failure.
`accumulate_evidence` remains available for refinement attempts.

The existing strict `from_component_c_dict` interface remains available.
Use `assess_component_c` for mixed valid and invalid candidate records.
The local C branch describes several extended fields as proposals. Confirm
those fields and query/request ID semantics with the team.

## Component E

The current E fixture accepts status, reference, value and missing.
`to_component_e_assessment_dict` now returns only those fields. It requires
`allow_lossy=True` for conditional, error, multi-citation or conflict
packages. Retain the complete EvidencePackage alongside any such conversion.
Conditional results map to insufficient only after this explicit choice.

This changes the earlier adapter behavior. E needs an agreed richer contract
to represent multiple citations, conflict findings, conditional status and
structured processing errors without loss.

## Verification

Representative C and E dataclass fixtures and refinement accumulation tests
passed in `tests/test_integration.py`. No live C/E execution was performed.
Component C and E source files were unchanged.
