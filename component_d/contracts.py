"""Core Pydantic v2 data contracts internal to Component D.

Design goals:
1. Preserve the full rich retrieval payload from Component C (chunk text,
   scores, metadata, provenance, document versions, section paths, and IDs).
2. Support accumulated evidence across multiple bounded refinement attempts.
3. Keep processing failures (ProcessingStatus.ERROR) strictly separate from
   evidence adequacy (EvidenceStatus: sufficient / conditionally_sufficient /
   insufficient). A failed reranker or invalid schema must NEVER be mislabeled
   as insufficient evidence.

Note: These models represent Component D's internal contracts. Translation from
Component C's proposed fields and into Component E's provisional interfaces is
isolated inside ``component_d/adapters.py``.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class EvidenceStatus(StrEnum):
    """Consistent evidence-sufficiency vocabulary from the D architecture."""

    SUFFICIENT = "sufficient"
    CONDITIONALLY_SUFFICIENT = "conditionally_sufficient"
    INSUFFICIENT = "insufficient"


class ProcessingStatus(StrEnum):
    """Execution status of Component D — always separate from EvidenceStatus."""

    OK = "ok"
    ERROR = "error"


class ProcessingError(BaseModel):
    """Structured representation of a processing or upstream failure."""

    model_config = ConfigDict(frozen=True)

    code: str = Field(min_length=1)
    message: str = Field(min_length=1)
    stage: str = Field(min_length=1)
    retryable: bool = False


class RetrievalSignals(BaseModel):
    """Upstream retrieval scores and signals carried forward from Component C."""

    model_config = ConfigDict(frozen=True)

    # Finite floats only (reject NaN/Inf). Not clamped to [0, 1] because cosine
    # similarity can be negative and BM25 scores are unbounded.
    vector_score: float | None = Field(default=None, allow_inf_nan=False)
    keyword_score: float | None = Field(default=None, allow_inf_nan=False)
    # Ranks from Component C are 1-based.
    fused_rank: int | None = Field(default=None, ge=1)
    retrieval_strategy: str | None = None
    sub_query_ids: tuple[str, ...] = ()


class RetrievalObservation(BaseModel):
    """One attempt's original scoring signals for a repeated chunk."""
    model_config = ConfigDict(frozen=True)
    attempt: int = Field(ge=0)
    signals: RetrievalSignals


class PermissionScope(BaseModel):
    """Trusted access-control scope used ONLY for permission-aware caching.

    Must come from the platform Identity object (e.g., via Component E), never
    from user-entered query text.
    """

    model_config = ConfigDict(frozen=True)

    tenant_id: str = Field(min_length=1)
    subjects: frozenset[str] = Field(min_length=1)
    user_id: str | None = None


class CandidateChunk(BaseModel):
    """Rich candidate chunk preserving all fields supplied by Component C."""

    model_config = ConfigDict(frozen=True)

    chunk_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    document_version: str = Field(default="unknown", min_length=1)
    text: str
    page_number: int | None = None
    parent_id: str | None = None
    section_path: tuple[str, ...] = ()
    provenance: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)
    signals: RetrievalSignals = Field(default_factory=RetrievalSignals)
    retrieval_attempt: int = Field(default=0, ge=0)
    retrieval_observations: tuple[RetrievalObservation, ...] = ()
    # Optional SC-05 citation/traceability fields preserved from C/B without inventing values.
    generation_id: str | None = None
    representation_id: str | None = None
    page_start: int | None = Field(default=None, ge=1)
    page_end: int | None = Field(default=None, ge=1)
    location: dict[str, Any] | None = None
    source_block_ids: tuple[str, ...] = ()
    exact_digest: str | None = None
    char_start: int | None = Field(default=None, ge=0)
    char_end: int | None = Field(default=None, ge=0)
    cell: str | None = None


class EvidenceInput(BaseModel):
    """Normalized input to Component D's pipeline.

    Designed so multiple retrieval attempts can be accumulated cleanly before
    re-running evidence assessment.
    """

    model_config = ConfigDict(frozen=True)

    request_id: str = Field(min_length=1)
    original_query: str
    candidates: tuple[CandidateChunk, ...] = ()
    upstream_status: str = Field(default="completed", min_length=1)
    upstream_status_reason: str | None = None
    upstream_warnings: tuple[str, ...] = ()
    upstream_error: ProcessingError | None = None
    permission_scope: PermissionScope | None = None
    seen_chunk_ids: frozenset[str] = frozenset()
    attempt: int = Field(default=0, ge=0)
    latest_retrieval_status: str | None = None

    @field_validator("upstream_status")
    @classmethod
    def _validate_upstream_status(cls, value: str) -> str:
        """Require a non-blank status string without assuming a fixed external enum."""
        normalized = value.strip()
        if not normalized:
            raise ValueError("upstream_status must be a non-blank string")
        return normalized


class CitationRef(BaseModel):
    """Traceable citation reference attached to the packaged evidence.

    Extended with optional SC-05 fields (`shared.citation_ref.v1`) so citations
    can carry Component A/B location, digest, representation, and span metadata
    for Component E's source revalidation without breaking existing callers.
    """

    model_config = ConfigDict(frozen=True)

    chunk_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    document_version: str = Field(default="unknown", min_length=1)
    page_number: int | None = None
    section_path: tuple[str, ...] = ()
    authority_level: str | None = None
    generation_id: str | None = None
    representation_id: str | None = None
    page_start: int | None = Field(default=None, ge=1)
    page_end: int | None = Field(default=None, ge=1)
    location: dict[str, Any] | None = None
    source_block_ids: tuple[str, ...] = ()
    exact_digest: str | None = None
    char_start: int | None = Field(default=None, ge=0)
    char_end: int | None = Field(default=None, ge=0)
    cell: str | None = None


class EvidencePackage(BaseModel):
    """Final output contract produced by Stage 8 for Component E.

    Enforces a strict invariant between ``processing_status``,
    ``evidence_status``, and ``error``:
    - When ``processing_status == OK``: ``evidence_status`` is required and
      ``error`` must be ``None``.
    - When ``processing_status == ERROR``: ``error`` is required and
      ``evidence_status`` must be ``None``.
    """

    model_config = ConfigDict(frozen=True)

    request_id: str = Field(min_length=1)
    processing_status: ProcessingStatus
    evidence_status: EvidenceStatus | None = None
    error: ProcessingError | None = None
    packed_context: str = ""
    citations: tuple[CitationRef, ...] = ()
    missing_information: tuple[str, ...] = ()
    conflicts: tuple[dict[str, Any], ...] = ()
    coverage_summary: dict[str, Any] = Field(default_factory=dict)
    provenance_summary: dict[str, Any] = Field(default_factory=dict)
    token_usage: dict[str, int] = Field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    overall_score: float | None = Field(default=None, ge=0.0, le=1.0)
    assessment_reason: str = ""
    decision_details: dict[str, Any] = Field(default_factory=dict)

    @field_validator("token_usage")
    @classmethod
    def _validate_token_usage(cls, value: dict[str, int]) -> dict[str, int]:
        """Ensure every reported token usage counter is non-negative."""
        for key, count in value.items():
            if count < 0:
                raise ValueError(f"token_usage[{key!r}] must be >= 0, got {count}")
        return value

    @model_validator(mode="after")
    def _validate_status_separation(self) -> EvidencePackage:
        if self.processing_status is ProcessingStatus.OK:
            if self.evidence_status is None:
                raise ValueError(
                    "evidence_status is required when processing_status is 'ok'"
                )
            if self.error is not None:
                raise ValueError(
                    "error must be None when processing_status is 'ok'"
                )
        elif self.processing_status is ProcessingStatus.ERROR:
            if self.error is None:
                raise ValueError(
                    "error is required when processing_status is 'error'"
                )
            if self.evidence_status is not None:
                raise ValueError(
                    "evidence_status must be None when processing_status is 'error'"
                )
        return self
