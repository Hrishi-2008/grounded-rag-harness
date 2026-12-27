"""Proposed versioned boundary contracts. Joint owner approval is pending."""
from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .adapters import from_component_c_dict
from .contracts import CitationRef, EvidenceInput, EvidencePackage, EvidenceStatus, ProcessingError, ProcessingStatus


class WireRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)


class CResultItem(WireRecord):
    chunk_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    document_version: str = Field(min_length=1)
    text: str
    # Nullable for non-PDF formats (DOCX, TXT, CSV, HTML) aligned with A v1.0 & C (P1-01).
    page_number: int | None
    parent_id: str | None
    section_path: list[str]
    sub_query_ids: list[str]
    vector_score: float | None
    keyword_score: float | None
    fused_rank: int = Field(ge=1)
    provenance: dict[str, Any]
    metadata: dict[str, Any]
    # Optional SC-03 / A+B traceability fields (defaulted for backward compatibility).
    block_id: str | None = None
    location: dict[str, Any] | None = None
    generation_id: str | None = None
    exact_digest: str | None = None
    page_start: int | None = Field(default=None, ge=1)
    page_end: int | None = Field(default=None, ge=1)


class CError(WireRecord):
    code: str = Field(min_length=1)
    message: str = Field(min_length=1)
    retryable: bool


class CRetrievalResult(WireRecord):
    """Exact field set of the inspected C snapshot, plus optional SC-03 fields."""
    query_id: str = Field(min_length=1)
    original_query: str
    retrieval_strategy: Literal["hybrid", "keyword"]
    status: Literal["completed", "empty", "exhausted", "error"]
    status_reason: str | None
    warnings: list[str]
    results: list[CResultItem]
    error: CError | None
    schema_version: str | None = None
    trace_id: str | None = None
    permission_scope_hash: str | None = None

    @model_validator(mode="after")
    def validate_status(self):
        if self.status != "completed" and self.results:
            raise ValueError("Non-completed retrieval must not contain results")
        if self.status != "error" and self.error is not None:
            raise ValueError("Only error retrieval may carry an error")
        return self


class RetrievalSnapshot(WireRecord):
    """Attempt wrapper for the proposed C snapshot adapter (attempt 0 = initial per SC-07)."""
    schema_version: Literal["component-d.c-snapshot.v1"] = "component-d.c-snapshot.v1"
    attempt: int = Field(ge=0)
    result: CRetrievalResult

    def to_evidence_input(self) -> EvidenceInput:
        return from_component_c_dict(self.result.model_dump(), attempt=self.attempt)


class AssessmentEnvelope(WireRecord):
    schema_version: Literal["component-d.assessment.v1"] = "component-d.assessment.v1"
    assessment_id: str = Field(min_length=1)
    package: EvidencePackage


class DecisionProjection(WireRecord):
    """Orchestration view. Resolve context_ref to the full assessment envelope."""
    schema_version: Literal["component-d.decision.v1"] = "component-d.decision.v1"
    assessment_id: str = Field(min_length=1)
    request_id: str = Field(min_length=1)
    processing_status: ProcessingStatus
    evidence_status: EvidenceStatus | None
    error: ProcessingError | None
    context_ref: str = Field(min_length=1)
    citations: tuple[CitationRef, ...]
    missing_information: tuple[str, ...]
    warnings: tuple[str, ...]
    analysis_incomplete: bool | None

    @model_validator(mode="after")
    def validate_status(self):
        if self.context_ref != self.assessment_id:
            raise ValueError("Context reference must identify the full assessment")
        if self.processing_status is ProcessingStatus.ERROR:
            if self.error is None or self.evidence_status is not None:
                raise ValueError("Processing error requires error and no evidence status")
        elif self.error is not None or self.evidence_status is None:
            raise ValueError("Successful processing requires evidence status and no error")
        return self


def project_decision(envelope: AssessmentEnvelope) -> DecisionProjection:
    p = envelope.package
    incomplete = p.decision_details.get("analysis_incomplete")
    if incomplete is not None and type(incomplete) is not bool:
        raise ValueError("analysis_incomplete must be boolean or absent")
    return DecisionProjection(assessment_id=envelope.assessment_id, request_id=p.request_id,
        processing_status=p.processing_status, evidence_status=p.evidence_status, error=p.error,
        context_ref=envelope.assessment_id, citations=p.citations, missing_information=p.missing_information,
        warnings=p.warnings, analysis_incomplete=incomplete)


def _check_json(value: Any) -> None:
    if value is None or isinstance(value, (str, bool, int, float)):
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _check_json(item)
        return
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise ValueError("Wire object keys must be strings")
        for item in value.values():
            _check_json(item)
        return
    raise ValueError(f"Unsupported wire value type: {type(value).__name__}")


def serialize_assessment(envelope: AssessmentEnvelope) -> str:
    return _serialize(envelope)


def _serialize(record: BaseModel) -> str:
    data = record.model_dump(mode="python")
    _check_json(data)
    # JSON arrays represent tuples. Non-finite numbers are rejected.
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _deserialize(payload: str, model, version):
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate wire field: {key}")
            result[key] = value
        return result

    data = json.loads(payload, object_pairs_hook=unique_object,
                      parse_constant=lambda value: (_ for _ in ()).throw(ValueError("Non-finite wire number")))
    if not isinstance(data, dict) or data.get("schema_version") != version:
        raise ValueError("Unsupported contract schema version")
    envelope = model.model_validate_json(payload)
    canonical_input = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    if _serialize(envelope) != canonical_input:
        raise ValueError("Contract contains missing, extra or noncanonical fields")
    return envelope


def deserialize_assessment(payload: str) -> AssessmentEnvelope:
    return _deserialize(payload, AssessmentEnvelope, "component-d.assessment.v1")


def serialize_decision(projection: DecisionProjection) -> str:
    return _serialize(projection)


def deserialize_decision(payload: str) -> DecisionProjection:
    return _deserialize(payload, DecisionProjection, "component-d.decision.v1")


def serialize_snapshot(snapshot: RetrievalSnapshot) -> str:
    return _serialize(snapshot)


def deserialize_snapshot(payload: str) -> RetrievalSnapshot:
    return _deserialize(payload, RetrievalSnapshot, "component-d.c-snapshot.v1")


class EvidenceRequirementBinding(WireRecord):
    """PROVISIONAL (OD-06): per-requirement binding for Component E's EvidenceMap."""
    key: str = Field(min_length=1)
    status: Literal["supported", "missing", "ambiguous", "conflicting"]
    citations: tuple[CitationRef, ...] = ()
    required_terms: tuple[str, ...] = ()
    binding: str | None = None


class EvidenceMapSidecar(WireRecord):
    """PROVISIONAL (OD-06 / SC-04): trusted sidecar paired with AssessmentEnvelope.

    Matches the fields inspected in `origin/Component-E:component_e/assessment.py`.
    Does not fabricate `representation_id`, `binding`, or `required_terms`.
    """
    schema_version: Literal["component-d.evidence-map.v1"] = "component-d.evidence-map.v1"
    request_id: str = Field(min_length=1)
    attempt: int = Field(ge=0)
    question: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    requirements: tuple[EvidenceRequirementBinding, ...]
    authoritative: tuple[str, ...] = ()
    complete: tuple[str, ...] = ()


def serialize_evidence_map(sidecar: EvidenceMapSidecar) -> str:
    return _serialize(sidecar)


def deserialize_evidence_map(payload: str) -> EvidenceMapSidecar:
    return _deserialize(payload, EvidenceMapSidecar, "component-d.evidence-map.v1")
