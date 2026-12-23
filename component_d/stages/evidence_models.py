"""Intermediate records shared by the evidence assessment stages."""
from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..contracts import CandidateChunk, CitationRef


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, allow_inf_nan=False)


class RankedEvidence(Record):
    chunk: CandidateChunk
    relevance: float = Field(ge=0, le=1)
    reranker_score: float = Field(ge=0, le=1)
    upstream_score: float = Field(ge=0, le=1)
    scoring_method: str = "unspecified"
    fallback_used: bool = False
    selection_reason: str | None = None


class AuthorityEvidence(Record):
    ranked: RankedEvidence
    level: str
    priority: int
    registry_status: str = "unregistered"
    recency: str = "unknown"
    declared_level: str | None = None
    policy_id: str = "legacy-provisional"
    policy_status: str = "provisional"
    authority_warnings: tuple[str, ...] = ()


class SourceRecord(Record):
    document_id: str
    document_version: str
    authority_level: str
    published_on: date | None = None
    effective_from: date | None = None
    expires_on: date | None = None

    @model_validator(mode="after")
    def validate_dates(self) -> SourceRecord:
        if self.effective_from and self.expires_on and self.expires_on < self.effective_from:
            raise ValueError("Source expiry precedes its effective date")
        return self


class Conflict(Record):
    left_id: str
    right_id: str
    subject: str
    detail: str
    confidence: float = Field(ge=0, le=1)
    left_document_id: str = ""
    right_document_id: str = ""
    left_version: str = ""
    right_version: str = ""
    temporal_status: str = "unknown"
    material: bool = True
    left_claim: str = ""
    right_claim: str = ""


class Claim(Record):
    text: str
    subject: str | None
    chunk_id: str
    document_id: str
    document_version: str
    index: int


class RelationScores(Record):
    entailment: float = Field(ge=0, le=1)
    contradiction: float = Field(ge=0, le=1)
    neutral: float = Field(ge=0, le=1)


class ClaimComparison(Record):
    left: Claim
    right: Claim
    relation: str
    confidence: float = Field(ge=0, le=1)
    temporal_status: str


class EvidenceGap(Record):
    chunk_id: str
    document_id: str
    document_version: str
    reason: str


class ConflictReport(Record):
    claims: tuple[Claim, ...] = ()
    comparisons: tuple[ClaimComparison, ...] = ()
    conflicts: tuple[Conflict, ...] = ()
    gaps: tuple[EvidenceGap, ...] = ()
    comparisons_skipped: int = 0


class QueryAspect(Record):
    id: str
    text: str
    mandatory: bool = True
    weight: float = Field(default=1, gt=0)
    intent: str = "unspecified"
    entities: tuple[str, ...] = ()
    requires_decomposition: bool = False


class SupportJudgment(Record):
    status: Literal["supported", "partial", "unsupported", "unknown"]
    confidence: float = Field(ge=0, le=1)
    quote: str = ""


class CoverageCell(Record):
    requirement_id: str
    chunk_id: str
    document_id: str
    document_version: str
    status: str
    confidence: float
    quote: str = ""


class Coverage(Record):
    covered: tuple[str, ...]
    missing: tuple[str, ...]
    mandatory_ratio: float = Field(ge=0, le=1)
    weighted_ratio: float = Field(default=0, ge=0, le=1)
    partial: tuple[str, ...] = ()
    requirements: tuple[QueryAspect, ...] = ()
    matrix: tuple[CoverageCell, ...] = ()
    pairs_skipped: int = Field(default=0, ge=0)


class ContextItem(Record):
    citation: CitationRef
    text: str
    tokens: int = Field(ge=0)
    truncated: bool = False
    compression: str = "none"
    source_spans: tuple[str, ...] = ()


class PackedContext(Record):
    text: str
    items: tuple[ContextItem, ...]
    token_usage: dict[str, int]
    warnings: tuple[str, ...] = ()
    token_count_mode: str = "unspecified"
    prompt_count_mode: str = "reserved"
