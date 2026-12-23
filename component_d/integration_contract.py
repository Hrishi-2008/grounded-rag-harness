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
    page_number: int
    parent_id: str | None
    section_path: list[str]
    sub_query_ids: list[str]
    vector_score: float | None
    keyword_score: float | None
    fused_rank: int = Field(ge=1)
    provenance: dict[str, Any]
    metadata: dict[str, Any]


class CError(WireRecord):
    code: str = Field(min_length=1)
    message: str = Field(min_length=1)
    retryable: bool


class CRetrievalResult(WireRecord):
    """Exact field set of the inspected C snapshot, not a C-owned schema."""
    query_id: str = Field(min_length=1)
    original_query: str
    retrieval_strategy: Literal["hybrid", "keyword"]
    status: Literal["completed", "empty", "exhausted", "error"]
    status_reason: str | None
    warnings: list[str]
    results: list[CResultItem]
    error: CError | None

    @model_validator(mode="after")
    def validate_status(self):
        if self.status != "completed" and self.results:
            raise ValueError("Non-completed retrieval must not contain results")
        if self.status != "error" and self.error is not None:
            raise ValueError("Only error retrieval may carry an error")
        return self


class RetrievalSnapshot(WireRecord):
    """Attempt wrapper for the proposed C snapshot adapter."""
    schema_version: Literal["component-d.c-snapshot.v1"] = "component-d.c-snapshot.v1"
    attempt: int = Field(ge=1)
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
