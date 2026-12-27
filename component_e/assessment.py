"""Bind a validated D assessment envelope to an explicit requirement map."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .contracts import Context, HarnessError
from .controller import Assessment, Retrieval
from .grounding import Package
from .support_wire import decode_assessment_envelope, decode_support_map


def snapshot_attempt(context_attempt: int) -> int:
    """Convert E's 1-based ``Context.attempt`` to D's 0-based ``RetrievalSnapshot.attempt``.

    Correspondence:
    - E attempt 1 (initial) -> D RetrievalSnapshot attempt 0
    - E attempt 2 (retry 1) -> D RetrievalSnapshot attempt 1
    - E attempt 3 (retry 2) -> D RetrievalSnapshot attempt 2

    ``SupportMap.attempt`` remains 1-based and must match ``Context.attempt``.
    """
    if type(context_attempt) is not int or context_attempt < 1:
        raise HarnessError("INVALID_ATTEMPT")
    return context_attempt - 1


def _extract_processing_error(error: object) -> tuple[str, str, bool]:
    """Validate D's ProcessingError metadata strictly without losing fields."""
    if not isinstance(error, dict):
        raise HarnessError("INVALID_ASSESSMENT")
    code = error.get("code")
    stage = error.get("stage")
    retryable = error.get("retryable")
    if (
        not isinstance(code, str)
        or not code.strip()
        or not isinstance(stage, str)
        or not stage.strip()
        or type(retryable) is not bool
    ):
        raise HarnessError("INVALID_ASSESSMENT")
    return code, stage, retryable


def adapt_assessment(
    envelope: dict[str, Any],
    request_id: str,
    package: Package | None = None,
    *,
    allow_conditional: bool = False,
) -> Assessment:
    """Strictly validate D's envelope and bind only explicit requirement maps.

    Per OD-07 and pre-merge remediation, ``conditionally_sufficient`` remains
    fail-closed (mapped to ``insufficient``) unless explicitly opted in.
    """
    validated = decode_assessment_envelope(envelope)
    data = validated["package"]
    if data["request_id"] != request_id:
        raise HarnessError("INVALID_ASSESSMENT")
    if data["processing_status"] == "error":
        if data["evidence_status"] is not None:
            raise HarnessError("INVALID_ASSESSMENT")
        code, stage, retryable = _extract_processing_error(data["error"])
        return Assessment(
            "error",
            error_code=code,
            error_stage=stage,
            retryable=retryable,
        )
    if data["processing_status"] != "ok" or data["error"] is not None:
        raise HarnessError("INVALID_ASSESSMENT")
    status = data["evidence_status"]
    if status == "insufficient":
        return Assessment("insufficient", missing=tuple(data["missing_information"]))
    if status == "conditionally_sufficient" and not allow_conditional:
        return Assessment("insufficient", missing=tuple(data["missing_information"]))
    if (
        status not in ("sufficient", "conditionally_sufficient")
        or data["conflicts"]
        or data["missing_information"]
        or data["decision_details"].get("analysis_incomplete", False) is not False
        or not package
    ):
        return Assessment("insufficient")
    if package.revision != validated["assessment_id"]:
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

    @classmethod
    def from_wire(cls, raw: object) -> "EvidenceMap":
        """Strictly decode a companion component-d.support-map.v1 payload."""
        request_id, attempt, question, package, authoritative, complete = (
            decode_support_map(raw)
        )
        return cls(request_id, attempt, question, package, authoritative, complete)

    def bind(
        self,
        context: Context,
        envelope: dict[str, Any],
        *,
        allow_conditional: bool = False,
    ) -> Assessment:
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
        return adapt_assessment(
            envelope,
            self.request_id,
            self.package,
            allow_conditional=allow_conditional,
        )


@dataclass(frozen=True)
class MappedAssessor:
    assess_evidence: Callable[
        [Context, Retrieval], tuple[dict[str, Any], EvidenceMap | None]
    ]
    allow_conditional: bool = False

    def assess(self, context: Context, hits: Retrieval) -> Assessment:
        raw_envelope, mapping = self.assess_evidence(context, hits)
        envelope = decode_assessment_envelope(raw_envelope)
        if mapping is None:
            if envelope["package"]["evidence_status"] == "sufficient":
                raise HarnessError("MISSING_EVIDENCE_MAP")
            return adapt_assessment(
                envelope,
                context.run.run_id,
                allow_conditional=self.allow_conditional,
            )
        if type(mapping) is not EvidenceMap:
            raise HarnessError("INVALID_EVIDENCE_MAP")
        return mapping.bind(
            context, envelope, allow_conditional=self.allow_conditional
        )
