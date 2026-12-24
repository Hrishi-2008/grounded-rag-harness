"""Bind a validated D assessment envelope to an explicit requirement map."""

from typing import Any

from .contracts import HarnessError
from .controller import Assessment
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
