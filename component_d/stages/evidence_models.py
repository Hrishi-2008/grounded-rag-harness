"""Intermediate records shared by the evidence assessment stages."""
from __future__ import annotations

from datetime import date, datetime
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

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
    content_verification: Literal["not_provided", "unverified", "matched", "mismatch"] = "not_provided"
    provenance_state: Literal["missing", "declared", "registered", "invalid"] = "missing"
    identity_mismatch: bool = False
    source_details: dict = Field(default_factory=dict)


class SourceRecord(Record):
    document_id: str = Field(min_length=1, max_length=512)
    document_version: str = Field(min_length=1, max_length=512)
    authority_level: str = Field(min_length=1, max_length=128)
    source_reference: str | None = Field(default=None, max_length=2048)
    source_category: str | None = Field(default=None, max_length=128)
    origin: str | None = Field(default=None, max_length=512)
    published_on: date | None = None
    modified_on: date | None = None
    retrieved_at: datetime | None = None
    effective_from: date | None = None
    expires_on: date | None = None
    superseded_by: str | None = Field(default=None, max_length=512)
    superseded_on: date | None = None
    document_fingerprint: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    chunk_fingerprints: dict[str, str] = Field(default_factory=dict, max_length=10000)

    @field_validator("published_on", "modified_on", "effective_from", "expires_on", "superseded_on", mode="before")
    @classmethod
    def date_only(cls, value):
        if value is None or type(value) is date:
            return value
        if isinstance(value, str):
            try:
                parsed = date.fromisoformat(value)
                if parsed.isoformat() == value:
                    return parsed
            except ValueError:
                pass
        raise ValueError("Expected an ISO date (YYYY-MM-DD)")

    @field_validator("retrieved_at", mode="before")
    @classmethod
    def aware_timestamp(cls, value):
        if value is None:
            return None
        if isinstance(value, str):
            try:
                value = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                raise ValueError("Expected an ISO timestamp with timezone") from None
        if not isinstance(value, datetime) or value.utcoffset() is None:
            raise ValueError("Expected a timezone-aware timestamp")
        return value

    @field_validator("chunk_fingerprints")
    @classmethod
    def valid_fingerprints(cls, value):
        if any(not key.strip() or len(key) > 512 or not re.fullmatch(r"[0-9a-f]{64}", digest)
               for key, digest in value.items()):
            raise ValueError("Chunk fingerprints must be lowercase SHA-256 hex values")
        return value

    @model_validator(mode="after")
    def validate_dates(self) -> SourceRecord:
        if self.effective_from and self.expires_on and self.expires_on < self.effective_from:
            raise ValueError("Source expiry precedes its effective date")
        if self.superseded_by == self.document_version:
            raise ValueError("A version cannot supersede itself")
        if self.superseded_on and not self.superseded_by:
            raise ValueError("Supersession date requires a replacement version")
        if self.effective_from and self.superseded_on and self.superseded_on < self.effective_from:
            raise ValueError("Supersession precedes the effective date")
        if any(not v.strip() for v in (self.document_id, self.document_version, self.authority_level)):
            raise ValueError("Source identity and authority label must not be blank")
        if any(v is not None and not v.strip() for v in
               (self.source_reference, self.source_category, self.origin, self.superseded_by)):
            raise ValueError("Optional source labels must be non-blank when supplied")
        if any(v != v.strip() for v in (self.document_id, self.document_version)):
            raise ValueError("Source identity must not have surrounding whitespace")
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
    classification: str = "potential"
    severity: str = "material"


class ClaimQuantity(Record):
    value: str
    unit: str


class Claim(Record):
    text: str
    subject: str | None
    chunk_id: str
    document_id: str
    document_version: str
    index: int
    predicate: str | None = None
    object_text: str | None = None
    negated: bool | None = None
    condition: str | None = None
    quantities: tuple[ClaimQuantity, ...] = ()
    time_references: tuple[str, ...] = ()
    start_char: int | None = None
    end_char: int | None = None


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
    method: str = "literal"


class EvidenceGap(Record):
    chunk_id: str
    document_id: str
    document_version: str
    reason: str
    requirement_id: str | None = None


class ConflictReport(Record):
    claims: tuple[Claim, ...] = ()
    comparisons: tuple[ClaimComparison, ...] = ()
    conflicts: tuple[Conflict, ...] = ()
    gaps: tuple[EvidenceGap, ...] = ()
    comparisons_skipped: int = 0
    comparisons_unresolved: int = 0
    analysis_warnings: tuple[str, ...] = ()


class QueryAspect(Record):
    id: str
    text: str
    mandatory: bool = True
    weight: float = Field(default=1, gt=0)
    intent: str = "unspecified"
    entities: tuple[str, ...] = ()
    requires_decomposition: bool = False
    original_query: str | None = None
    temporal_constraints: tuple[str, ...] = ()
    numerical_constraints: tuple[str, ...] = ()
    conditions: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()
    expected_evidence: str = "unspecified"


class SupportJudgment(Record):
    status: Literal["supported", "partial", "unsupported", "unknown", "contradicted"]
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
    skipped_by_requirement: dict[str, int] = Field(default_factory=dict)
    unresolved_dependencies: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    contradicted: tuple[str, ...] = ()
    analysis_qualified: bool = False


class ContextItem(Record):
    citation: CitationRef
    text: str
    tokens: int = Field(ge=0)
    truncated: bool = False
    compression: str = "none"
    source_spans: tuple[str, ...] = ()
    inclusion_reason: str = "ranked_evidence"
    source_offsets: tuple[tuple[int, int], ...] = ()


class PackedContext(Record):
    text: str
    items: tuple[ContextItem, ...]
    token_usage: dict[str, int]
    warnings: tuple[str, ...] = ()
    token_count_mode: str = "unspecified"
    prompt_count_mode: str = "reserved"
    exclusions: tuple[dict[str, str], ...] = ()
