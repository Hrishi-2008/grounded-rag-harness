"""Provisional boundary adapters isolating Component C and E interfaces.

IMPORTANT — PROVISIONAL INTERFACES ONLY:
- Component C's `RetrievalResultSet` contains several fields marked as
  PROPOSALS in `c_retrieval/contract.py` (`original_query`, `status_reason`,
  `warnings`, `error`, `sub_query_ids`, `section_path`, `document_version`,
  `parent_id`). They are NOT final team contracts yet.
- Component E's `Assessment` dataclass in `component_e/controller.py` is a
  minimal mock fixture interface (`status`, single `reference`, single `value`,
  `missing`). It is NOT the final production D -> E contract.

By isolating all translation logic in this single file, Component D's eight
stages only speak `component_d.contracts` models. If the team changes a field
name in C or E later, we only update this adapter.
"""

from __future__ import annotations

from typing import Any, Protocol
import warnings

from .contracts import (
    CandidateChunk,
    EvidenceInput,
    EvidencePackage,
    EvidenceStatus,
    PermissionScope,
    ProcessingError,
    ProcessingStatus,
    RetrievalSignals,
    RetrievalObservation,
)


class _HasToDict(Protocol):
    """Minimal duck-type protocol so D does not need to import c_retrieval."""

    def to_dict(self) -> dict[str, Any]: ...


def extract_component_c_envelope(payload: dict[str, Any]) -> tuple[dict[str, Any], list[Any]]:
    """Validate only the top-level Component C response envelope.

    PROVISIONAL: Matches `origin/feat/component-c-retrieval` as inspected.

    Separating envelope validation from individual candidate parsing lets
    Stage 1 (Input Validation) inspect each raw candidate record and report
    per-record rejection reasons instead of failing the entire batch on a
    single malformed chunk.
    """
    if not isinstance(payload, dict):
        raise ValueError("Component C payload must be a dict")

    query_id = payload.get("query_id")
    if not isinstance(query_id, str) or not query_id.strip():
        raise ValueError("Component C payload missing non-empty 'query_id'")

    original_query = payload.get("original_query", "")
    if not isinstance(original_query, str):
        raise ValueError("'original_query' must be a string")

    raw_status = payload.get("status", "completed")
    if not isinstance(raw_status, str) or not raw_status.strip():
        raise ValueError("'status' must be a non-empty string")

    strategy = payload.get("retrieval_strategy")
    if strategy is not None and not isinstance(strategy, str):
        raise ValueError("'retrieval_strategy' must be a string or None")
    if isinstance(strategy, str):
        # C emits lowercase on the wire ("hybrid" | "keyword"), uppercase internally.
        strategy = strategy.lower()

    raw_error = payload.get("error")
    upstream_error: ProcessingError | None = None
    if raw_error is not None:
        if not isinstance(raw_error, dict):
            raise ValueError("'error' must be a dict or None")
        upstream_error = ProcessingError(
            code=str(raw_error.get("code", "upstream_error")),
            message=str(raw_error.get("message", "Component C reported an error")),
            stage="component_c",
            retryable=bool(raw_error.get("retryable", False)),
        )

    raw_warnings = payload.get("warnings", [])
    if not isinstance(raw_warnings, list):
        raise ValueError("'warnings' must be a list")

    raw_results = payload.get("results", [])
    if not isinstance(raw_results, list):
        raise ValueError("'results' must be a list")

    envelope = {
        "request_id": query_id,
        "original_query": original_query,
        "retrieval_strategy": strategy,
        "upstream_status": raw_status.strip(),
        "upstream_status_reason": payload.get("status_reason"),
        "upstream_warnings": tuple(raw_warnings),
        "upstream_error": upstream_error,
    }
    return envelope, raw_results


def from_component_c_dict(
    payload: dict[str, Any],
    *,
    permission_scope: PermissionScope | None = None,
    attempt: int = 0,
) -> EvidenceInput:
    """Convert a Component C result dictionary into D's ``EvidenceInput``.

    PROVISIONAL: Matches `origin/feat/component-c-retrieval` as inspected.
    Preserves chunk text, retrieval scores, metadata, provenance, document
    versions, section paths, parent IDs, and upstream warnings/errors.

    Note: This helper parses every item strictly and raises ``ValueError`` if a
    mandatory candidate field (``chunk_id``, ``document_id``, ``text``) is
    malformed. When per-record rejection reporting is needed, use
    ``extract_component_c_envelope()`` and delegate candidate validation to
    Stage 1.
    """
    envelope, raw_results = extract_component_c_envelope(payload)
    strategy = envelope["retrieval_strategy"]

    candidates: list[CandidateChunk] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(raw_results):
        if not isinstance(item, dict):
            raise ValueError(f"Result item {index} must be a dict")

        chunk_id = item.get("chunk_id")
        if not isinstance(chunk_id, str) or not chunk_id.strip():
            raise ValueError(f"Result item {index} missing non-empty 'chunk_id'")

        document_id = item.get("document_id")
        if not isinstance(document_id, str) or not document_id.strip():
            raise ValueError(f"Result item {index} missing non-empty 'document_id'")

        text = item.get("text")
        if not isinstance(text, str):
            raise ValueError(f"Result item {index} 'text' must be a string")

        raw_version = item.get("document_version")
        if isinstance(raw_version, str) and raw_version.strip():
            document_version = raw_version
        else:
            raise ValueError(
                f"Result item {index} 'document_version' is required and must be a non-empty string"
            )

        raw_sub_query_ids = item.get("sub_query_ids") or ()
        if not isinstance(raw_sub_query_ids, (list, tuple)):
            raise ValueError(f"Result item {index} 'sub_query_ids' must be a list or tuple")

        signals = RetrievalSignals(
            vector_score=item.get("vector_score"),
            keyword_score=item.get("keyword_score"),
            fused_rank=item.get("fused_rank"),
            retrieval_strategy=strategy,
            sub_query_ids=tuple(raw_sub_query_ids),
        )

        raw_source_block_ids = item.get("source_block_ids")
        if raw_source_block_ids is not None:
            if not isinstance(raw_source_block_ids, (list, tuple)) or not all(
                isinstance(b, str) for b in raw_source_block_ids
            ):
                raise ValueError(f"Result item {index} 'source_block_ids' must be a list/tuple of strings")
            source_block_ids = tuple(raw_source_block_ids)
        elif isinstance(item.get("block_id"), str) and item["block_id"].strip():
            source_block_ids = (item["block_id"],)
        else:
            source_block_ids = ()

        raw_location = item.get("location")
        if raw_location is not None and not isinstance(raw_location, dict):
            raise ValueError(f"Result item {index} 'location' must be a dict or None")

        # Preserve every proposed/optional field without inventing missing data.
        candidates.append(
            CandidateChunk(
                chunk_id=chunk_id,
                document_id=document_id,
                document_version=document_version,
                text=text,
                page_number=item.get("page_number"),
                parent_id=item.get("parent_id"),
                section_path=tuple(item.get("section_path") or ()),
                provenance=dict(item.get("provenance") or {}),
                metadata=dict(item.get("metadata") or {}),
                signals=signals,
                retrieval_attempt=attempt,
                generation_id=item.get("generation_id"),
                representation_id=item.get("representation_id"),
                page_start=item.get("page_start"),
                page_end=item.get("page_end"),
                location=dict(raw_location) if raw_location is not None else None,
                source_block_ids=source_block_ids,
                exact_digest=item.get("exact_digest"),
                char_start=item.get("char_start"),
                char_end=item.get("char_end"),
                cell=item.get("cell"),
            )
        )
        seen_ids.add(chunk_id)

    return EvidenceInput(
        request_id=envelope["request_id"],
        original_query=envelope["original_query"],
        candidates=tuple(candidates),
        upstream_status=envelope["upstream_status"],
        upstream_status_reason=envelope["upstream_status_reason"],
        upstream_warnings=envelope["upstream_warnings"],
        upstream_error=envelope["upstream_error"],
        permission_scope=permission_scope,
        seen_chunk_ids=frozenset(seen_ids),
        attempt=attempt,
    )


def from_component_c_result(
    result: _HasToDict,
    *,
    permission_scope: PermissionScope | None = None,
    attempt: int = 0,
) -> EvidenceInput:
    """Convert a Component C ``RetrievalResultSet``-like object into ``EvidenceInput``."""
    return from_component_c_dict(
        result.to_dict(),
        permission_scope=permission_scope,
        attempt=attempt,
    )


def accumulate_evidence(
    previous: EvidenceInput,
    incoming: EvidenceInput,
) -> EvidenceInput:
    """Merge newly retrieved candidates with prior attempts during refinement.

    Rules:
    - Reject accumulation if ``request_id`` or ``permission_scope`` differs
      (including scoped vs. unscoped evidence) so cached or accumulated chunks
      can never mix access-control scopes.
    - Keep chunks with different ``document_version`` values separate so later
      stages can detect version conflicts.
    - Deduplicate only identical ``(document_id, document_version, chunk_id)`` references,
      keeping the first occurrence's text/metadata while preserving the
      order-preserving union of ``sub_query_ids``.
    - Union ``seen_chunk_ids`` and preserve unique ``upstream_warnings``.
    - Reflect the latest attempt number, upstream status, and error.
    """
    if previous.request_id != incoming.request_id:
        raise ValueError(
            "Cannot accumulate evidence across different request_id values: "
            f"{previous.request_id!r} != {incoming.request_id!r}"
        )
    if previous.original_query and incoming.original_query and previous.original_query != incoming.original_query:
        raise ValueError("Cannot accumulate evidence for different queries")
    if incoming.attempt < previous.attempt:
        raise ValueError("Cannot accumulate retrieval attempts out of order")

    if previous.permission_scope != incoming.permission_scope:
        raise ValueError(
            "Cannot accumulate evidence across different permission scopes"
        )

    merged: list[CandidateChunk] = []
    index_by_key: dict[tuple[str, str, str], int] = {}
    for chunk in (*previous.candidates, *incoming.candidates):
        key = (chunk.document_id, chunk.document_version, chunk.chunk_id)
        if key not in index_by_key:
            index_by_key[key] = len(merged)
            merged.append(chunk)
        else:
            existing_idx = index_by_key[key]
            existing = merged[existing_idx]
            if (existing.text, existing.page_number, existing.section_path, existing.parent_id,
                existing.provenance, existing.metadata) != (
                    chunk.text, chunk.page_number, chunk.section_path, chunk.parent_id,
                    chunk.provenance, chunk.metadata):
                raise ValueError("Conflicting content or location for the same chunk reference")
            combined_sub_queries = tuple(
                dict.fromkeys((*existing.signals.sub_query_ids, *chunk.signals.sub_query_ids))
            )
            observations = (
                *(existing.retrieval_observations or
                  (RetrievalObservation(attempt=existing.retrieval_attempt, signals=existing.signals),)),
                *(chunk.retrieval_observations or
                  (RetrievalObservation(attempt=chunk.retrieval_attempt, signals=chunk.signals),)))
            unique = tuple(dict.fromkeys(o.model_dump_json() for o in observations))
            updated_signals = existing.signals.model_copy(update={"sub_query_ids": combined_sub_queries})
            merged[existing_idx] = existing.model_copy(update={"signals": updated_signals,
                "retrieval_observations": tuple(RetrievalObservation.model_validate_json(o) for o in unique)})

    warnings = list(dict.fromkeys((*previous.upstream_warnings, *incoming.upstream_warnings)))

    return EvidenceInput(
        request_id=incoming.request_id,
        original_query=incoming.original_query or previous.original_query,
        candidates=tuple(merged),
        upstream_status=("completed" if merged and incoming.upstream_status in ("empty", "exhausted")
                         else incoming.upstream_status),
        upstream_status_reason=incoming.upstream_status_reason,
        upstream_warnings=tuple(warnings),
        upstream_error=incoming.upstream_error,
        permission_scope=incoming.permission_scope,
        seen_chunk_ids=previous.seen_chunk_ids | incoming.seen_chunk_ids,
        attempt=max(previous.attempt, incoming.attempt),
        latest_retrieval_status=incoming.upstream_status,
    )


def to_component_e_assessment_dict(package: EvidencePackage, *, allow_lossy: bool = False) -> dict[str, Any]:
    """Map D's ``EvidencePackage`` to Component E's provisional ``Assessment`` shape.

    PROVISIONAL & LOSSY: Matches the mock fixture interface in
    `origin/Component-E:component_e/controller.py` (`status`, `reference`,
    `value`, `missing`).

    Important mapping decisions:
    - Processing failure (`ProcessingStatus.ERROR`) -> `status="error"`.
    - `EvidenceStatus.SUFFICIENT` -> `status="sufficient"`.
    - `EvidenceStatus.INSUFFICIENT` -> `status="insufficient"`.
    - `EvidenceStatus.CONDITIONALLY_SUFFICIENT` -> conservatively mapped to
      `status="insufficient"` until Component E approves a dedicated
      `conditionally_sufficient` or `partial` assessment status. Missing
      requirements are preserved as factual entries without injecting
      unapproved synthetic labels.
    """
    if not allow_lossy and (package.processing_status is ProcessingStatus.ERROR
                            or package.evidence_status is EvidenceStatus.CONDITIONALLY_SUFFICIENT
                            or len(package.citations) > 1 or package.conflicts):
        raise ValueError("Component E Assessment cannot represent the full package; "
                         "retain the package and explicitly enable allow_lossy")
    warnings.warn("Legacy E assessment omits full citations, conflicts, coverage, provenance, warnings, "
                  "token usage and decision details, and may collapse statuses; "
                  "use the versioned assessment envelope and decision projection",
                  UserWarning, stacklevel=2)
    if package.processing_status is ProcessingStatus.ERROR:
        return {
            "status": "error",
            "reference": "",
            "value": "",
            "missing": (),
        }

    if package.evidence_status is EvidenceStatus.SUFFICIENT:
        e_status = "sufficient"
    elif package.evidence_status is EvidenceStatus.CONDITIONALLY_SUFFICIENT:
        # Provisional: E's current Assessment Literal only accepts
        # "sufficient" | "insufficient" | "error". Do NOT silently claim
        # conditionally sufficient evidence is fully sufficient.
        e_status = "insufficient"
    else:
        e_status = "insufficient"

    primary_ref = package.citations[0].chunk_id if package.citations else ""
    return {
        "status": e_status,
        "reference": primary_ref,
        "value": package.packed_context,
        "missing": package.missing_information,
    }
