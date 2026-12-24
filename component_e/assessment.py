"""Bind a validated D assessment envelope to an explicit requirement map."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .contracts import Context, HarnessError
from .controller import Assessment, Retrieval
from .grounding import Package


def adapt_assessment(
    envelope: dict[str, Any], request_id: str, package: Package | None = None
) -> Assessment:
    """D v1 does not yet supply the per-requirement span map. Never infer it."""
    data = envelope["package"]
    if (
        envelope["schema_version"] != "component-d.assessment.v1"
        or data["request_id"] != request_id
        or data["processing_status"] != "ok"
        or data["error"] is not None
    ):
        raise HarnessError("INVALID_ASSESSMENT")
    if data["evidence_status"] == "insufficient":
        return Assessment("insufficient", missing=tuple(data["missing_information"]))
    if (
        data["evidence_status"] != "sufficient"
        or data["conflicts"]
        or data["missing_information"]
        or data["decision_details"].get("analysis_incomplete", False) is not False
        or not package
    ):
        return Assessment("insufficient")
    if package.revision != envelope["assessment_id"]:
        raise HarnessError("STALE_ASSESSMENT")
    expected = {
        (c.chunk, c.document, c.version, c.page)
        for r in package.requirements
        for c in r.citations
    }
    received = {
        (c["chunk_id"], c["document_id"], c["document_version"], c["page_number"])
        for c in data["citations"]
    }
    if not expected or received != expected or len(received) != len(data["citations"]):
        raise HarnessError("ASSESSMENT_CITATIONS")
    return Assessment("sufficient", package=package)


@dataclass(frozen=True)
class EvidenceMap:
    """Trusted D sidecar. Each decision names its exact spans and scope.
    D must bind the run, attempt, verbatim question and assessment revision
    and attest authority and complete context for every supported requirement.
    """

    request_id: str
    attempt: int
    question: str
    package: Package
    authoritative: frozenset[str]
    complete: frozenset[str]

    def bind(self, context: Context, envelope: dict[str, Any]) -> Assessment:
        supported = [r for r in self.package.requirements if r.status == "supported"]
        keys = frozenset(r.key for r in supported)
        if (
            self.request_id != context.run.run_id
            or self.attempt != context.attempt
            or self.question != context.request.query
            or not keys
            or len(keys) != len(supported)
            or self.authoritative != keys
            or self.complete != keys
            or any(
                not r.citations
                or not r.required_terms
                or any(not c.binding or not c.representation_id for c in r.citations)
                for r in supported
            )
        ):
            raise HarnessError("INVALID_EVIDENCE_MAP")
        return adapt_assessment(envelope, self.request_id, self.package)


@dataclass(frozen=True)
class MappedAssessor:
    assess_evidence: Callable[
        [Context, Retrieval], tuple[dict[str, Any], EvidenceMap | None]
    ]

    def assess(self, context: Context, hits: Retrieval) -> Assessment:
        envelope, mapping = self.assess_evidence(context, hits)
        if mapping is None:
            if envelope["package"]["evidence_status"] == "sufficient":
                raise HarnessError("MISSING_EVIDENCE_MAP")
            return adapt_assessment(envelope, context.run.run_id)
        if type(mapping) is not EvidenceMap:
            raise HarnessError("INVALID_EVIDENCE_MAP")
        return mapping.bind(context, envelope)
