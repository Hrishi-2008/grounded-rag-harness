"""Proposed versioned boundary contracts. Joint owner approval is pending."""
from __future__ import annotations

import json
import re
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


_SUPPORT_ID_PATTERN = r"^[\w.-]{1,64}$"


def _check_unique_non_blank(values: tuple[str, ...], field_name: str, *, allow_empty: bool = True) -> None:
    if not allow_empty and not values:
        raise ValueError(f"{field_name} must not be empty")
    seen: set[str] = set()
    for item in values:
        if not item.strip():
            raise ValueError(f"{field_name} entries must be non-blank")
        if item in seen:
            raise ValueError(f"{field_name} contains duplicate entry: {item!r}")
        seen.add(item)


class SupportAnchor(WireRecord):
    """Anchor metadata for `component-d.support-map.v1` citations."""
    block_id: str = Field(min_length=1)
    kind: str = Field(min_length=1)
    start: int | None = None
    end: int | None = None
    ref: str | None = None
    heading_path: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_anchor(self):
        if not self.block_id.strip() or not self.kind.strip():
            raise ValueError("Anchor block_id and kind must be non-blank")
        _check_unique_non_blank(self.heading_path, "heading_path")
        return self


class SupportCitation(WireRecord):
    """Exact citation wire format expected by Component E's `support_wire.py`."""
    chunk_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    document_version: str = Field(min_length=1)
    page_number: int | None = Field(default=None, ge=1)
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    digest: str = Field(min_length=1)
    representation_id: str = Field(min_length=1)
    binding: str = Field(min_length=1)
    cell: str | None = None
    source_type: str = "pdf"
    anchors: tuple[SupportAnchor, ...] = ()
    page_label: str | None = None
    span_digest: str | None = None
    authorization_revision: str | None = None
    policy_version: str | None = None

    @model_validator(mode="after")
    def validate_citation(self):
        for name in ("chunk_id", "document_id", "document_version", "digest", "representation_id", "binding"):
            if not getattr(self, name).strip():
                raise ValueError(f"Citation {name} must be non-blank")
        if self.end <= self.start:
            raise ValueError("Citation end must be greater than start")
        return self


class SupportRequirement(WireRecord):
    """Per-requirement entry for `component-d.support-map.v1`."""
    key: str = Field(pattern=_SUPPORT_ID_PATTERN)
    status: Literal["supported", "missing", "ambiguous", "conflicting"]
    citations: tuple[SupportCitation, ...] = ()
    required_terms: tuple[str, ...] = ()
    depends_on: tuple[str, ...] = ()
    synthesize: bool = False
    high_risk: bool = False
    descriptive_ocr: bool = False

    @model_validator(mode="after")
    def validate_requirement(self):
        _check_unique_non_blank(self.required_terms, "required_terms")
        _check_unique_non_blank(self.depends_on, "depends_on")
        chunk_ids = [c.chunk_id for c in self.citations]
        if len(chunk_ids) != len(set(chunk_ids)):
            raise ValueError("Requirement citations must have unique chunk_id values")
        if self.status == "supported" and (not self.citations or not self.required_terms):
            raise ValueError("Supported requirement requires non-empty citations and required_terms")
        return self


class SupportMapSidecar(WireRecord):
    """OD-06 Option 1: exact `component-d.support-map.v1` sidecar expected by E.

    Matches `origin/Component-E:component_e/support_wire.py` (`decode_support_map`).
    Does not invent missing `representation_id`, `digest`, `binding`, or `required_terms`.
    """
    schema_version: Literal["component-d.support-map.v1"] = "component-d.support-map.v1"
    request_id: str = Field(min_length=1)
    attempt: int = Field(ge=1)
    question: str = Field(min_length=1)
    assessment_id: str = Field(pattern=_SUPPORT_ID_PATTERN)
    authoritative: tuple[str, ...] = Field(min_length=1)
    complete: tuple[str, ...] = Field(min_length=1)
    requirements: tuple[SupportRequirement, ...] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def validate_support_map(self):
        if not self.request_id.strip() or not self.question.strip():
            raise ValueError("request_id and question must be non-blank")
        _check_unique_non_blank(self.authoritative, "authoritative", allow_empty=False)
        _check_unique_non_blank(self.complete, "complete", allow_empty=False)
        keys = [r.key for r in self.requirements]
        if len(keys) != len(set(keys)):
            raise ValueError("Requirement keys must be unique")
        graph = {r.key: r.depends_on for r in self.requirements}
        visiting: set[str] = set()
        visited: set[str] = set()

        def has_cycle(node: str) -> bool:
            if node in visiting:
                return True
            if node in visited:
                return False
            visiting.add(node)
            for dep in graph.get(node, ()):
                if dep not in graph or has_cycle(dep):
                    return True
            visiting.remove(node)
            visited.add(node)
            return False

        if any(has_cycle(k) for k in graph):
            raise ValueError("Requirement depends_on graph contains missing keys or a cycle")
        return self


def serialize_support_map(sidecar: SupportMapSidecar) -> str:
    return _serialize(sidecar)


def deserialize_support_map(payload: str) -> SupportMapSidecar:
    return _deserialize(payload, SupportMapSidecar, "component-d.support-map.v1")


# Backward-compatible aliases (OD-06 Option 1 standardized on component-d.support-map.v1).
EvidenceRequirementBinding = SupportRequirement
EvidenceMapSidecar = SupportMapSidecar


def serialize_evidence_map(sidecar: SupportMapSidecar) -> str:
    return serialize_support_map(sidecar)


def deserialize_evidence_map(payload: str) -> SupportMapSidecar:
    return deserialize_support_map(payload)
