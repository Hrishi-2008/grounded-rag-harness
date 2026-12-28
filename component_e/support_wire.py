"""Strict wire decoders for Component D assessment envelopes and companion SupportMaps (SC-04 / OD-06)."""

from __future__ import annotations

import re
from typing import Any, TypeGuard

from .contracts import HarnessError
from .grounding import Package, Requirement
from .sources import Anchor, Citation

ASSESSMENT_SCHEMA_VERSION = "component-d.assessment.v1"
SUPPORT_MAP_SCHEMA_VERSION = "component-d.support-map.v1"

_VALID_EVIDENCE_STATUSES = frozenset(
    {"sufficient", "insufficient", "conditionally_sufficient"}
)
_VALID_REQ_STATUSES = frozenset({"supported", "missing", "ambiguous", "conflicting"})
_ID_PATTERN = re.compile(r"[\w.-]{1,64}")


def _non_blank(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value.strip())


def _strict_page(value: object) -> TypeGuard[int | None]:
    return value is None or (type(value) is int and value >= 1)


def _unique_strings(items: object, *, allow_empty: bool = True) -> tuple[str, ...]:
    if not isinstance(items, list) or (not allow_empty and not items):
        raise HarnessError("INVALID_EVIDENCE_MAP")
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if not _non_blank(item) or item in seen:
            raise HarnessError("INVALID_EVIDENCE_MAP")
        seen.add(item)
        out.append(item)
    return tuple(out)


def decode_assessment_envelope(raw: object) -> dict[str, Any]:
    """Strictly validate a component-d.assessment.v1 envelope before binding.

    Rejects unknown schema versions, missing or mistyped fields, boolean page
    numbers, inconsistent processing/error combinations, and duplicate citations.
    """
    if not isinstance(raw, dict):
        raise HarnessError("INVALID_ASSESSMENT")
    if (
        raw.get("schema_version") != ASSESSMENT_SCHEMA_VERSION
        or not _non_blank(raw.get("assessment_id"))
        or not isinstance(raw.get("package"), dict)
    ):
        raise HarnessError("INVALID_ASSESSMENT")
    data = raw["package"]
    if not _non_blank(data.get("request_id")):
        raise HarnessError("INVALID_ASSESSMENT")
    proc_status = data.get("processing_status")
    error = data.get("error")
    if proc_status not in ("ok", "error"):
        raise HarnessError("INVALID_ASSESSMENT")
    if proc_status == "ok" and error is not None:
        raise HarnessError("INVALID_ASSESSMENT")
    if proc_status == "error" and error is None:
        raise HarnessError("INVALID_ASSESSMENT")
    evidence_status = data.get("evidence_status")
    if evidence_status is not None and evidence_status not in _VALID_EVIDENCE_STATUSES:
        raise HarnessError("INVALID_ASSESSMENT")
    if proc_status == "ok" and evidence_status is None:
        raise HarnessError("INVALID_ASSESSMENT")
    citations = data.get("citations")
    conflicts = data.get("conflicts")
    missing = data.get("missing_information")
    details = data.get("decision_details")
    if (
        not isinstance(citations, list)
        or not isinstance(conflicts, list)
        or not isinstance(missing, list)
        or not all(_non_blank(m) for m in missing)
        or not isinstance(details, dict)
    ):
        raise HarnessError("INVALID_ASSESSMENT")
    if "analysis_incomplete" in details and type(details["analysis_incomplete"]) is not bool:
        raise HarnessError("INVALID_ASSESSMENT")
    seen_citations: set[tuple[str, str, str, int | None]] = set()
    for c in citations:
        if not isinstance(c, dict):
            raise HarnessError("INVALID_ASSESSMENT")
        chunk_id = c.get("chunk_id")
        doc_id = c.get("document_id")
        doc_ver = c.get("document_version")
        page = c.get("page_number")
        if (
            not _non_blank(chunk_id)
            or not _non_blank(doc_id)
            or not _non_blank(doc_ver)
            or not _strict_page(page)
        ):
            raise HarnessError("INVALID_ASSESSMENT")
        key = (chunk_id, doc_id, doc_ver, page)
        if key in seen_citations:
            raise HarnessError("ASSESSMENT_CITATIONS")
        seen_citations.add(key)
    return raw


def _decode_citation(raw: object) -> Citation:
    if not isinstance(raw, dict):
        raise HarnessError("INVALID_EVIDENCE_MAP")
    chunk_id = raw.get("chunk_id")
    doc_id = raw.get("document_id")
    doc_ver = raw.get("document_version")
    page = raw.get("page_number")
    start = raw.get("start")
    end = raw.get("end")
    digest = raw.get("digest")
    rep_id = raw.get("representation_id")
    binding = raw.get("binding")
    if (
        not _non_blank(chunk_id)
        or not _non_blank(doc_id)
        or not _non_blank(doc_ver)
        or not _strict_page(page)
        or type(start) is not int
        or type(end) is not int
        or not 0 <= start < end
        or not _non_blank(digest)
        or not _non_blank(rep_id)
        or not _non_blank(binding)
    ):
        raise HarnessError("INVALID_EVIDENCE_MAP")
    anchors_raw = raw.get("anchors", [])
    if not isinstance(anchors_raw, list):
        raise HarnessError("INVALID_EVIDENCE_MAP")
    anchors = []
    for a in anchors_raw:
        if not isinstance(a, dict) or not _non_blank(a.get("block_id")) or not _non_blank(a.get("kind")):
            raise HarnessError("INVALID_EVIDENCE_MAP")
        hp = _unique_strings(a.get("heading_path", []))
        a_start = a.get("start")
        a_end = a.get("end")
        if (a_start is not None and type(a_start) is not int) or (
            a_end is not None and type(a_end) is not int
        ):
            raise HarnessError("INVALID_EVIDENCE_MAP")
        anchors.append(
            Anchor(
                a["block_id"],
                a["kind"],
                a_start,
                a_end,
                a.get("ref"),
                hp,
            )
        )
    return Citation(
        chunk=chunk_id,
        document=doc_id,
        version=doc_ver,
        page=page,
        digest=digest,
        start=start,
        end=end,
        cell=raw.get("cell"),
        source_type=raw.get("source_type", "pdf"),
        anchors=tuple(anchors),
        representation_id=rep_id,
        binding=binding,
        page_label=raw.get("page_label"),
        span_digest=raw.get("span_digest"),
        authorization_revision=raw.get("authorization_revision"),
        policy_version=raw.get("policy_version"),
    )


def _has_cycle(requirements: tuple[Requirement, ...]) -> bool:
    graph = {r.key: r.depends_on for r in requirements}
    visiting: set[str] = set()
    visited: set[str] = set()

    def dfs(node: str) -> bool:
        if node in visiting:
            return True
        if node in visited:
            return False
        visiting.add(node)
        for dep in graph.get(node, ()):
            if dep not in graph or dfs(dep):
                return True
        visiting.remove(node)
        visited.add(node)
        return False

    return any(dfs(k) for k in graph)


def decode_support_map(raw: object) -> tuple[str, int, str, Package, frozenset[str], frozenset[str]]:
    """Strictly decode a companion component-d.support-map.v1 payload.

    Checks duplicates before converting arrays to sets, validates citation
    bindings, rejects unknown schema versions and dependency cycles, and
    returns constructor fields for ``EvidenceMap``.
    """
    if not isinstance(raw, dict):
        raise HarnessError("INVALID_EVIDENCE_MAP")
    if (
        raw.get("schema_version") != SUPPORT_MAP_SCHEMA_VERSION
        or not _non_blank(raw.get("request_id"))
        or not _non_blank(raw.get("question"))
        or not _non_blank(raw.get("assessment_id"))
        or not _ID_PATTERN.fullmatch(raw["assessment_id"])
        or type(raw.get("attempt")) is not int
        or raw["attempt"] < 1
    ):
        raise HarnessError("INVALID_EVIDENCE_MAP")
    authoritative = frozenset(_unique_strings(raw.get("authoritative"), allow_empty=False))
    complete = frozenset(_unique_strings(raw.get("complete"), allow_empty=False))
    reqs_raw = raw.get("requirements")
    if not isinstance(reqs_raw, list) or not reqs_raw or len(reqs_raw) > 32:
        raise HarnessError("INVALID_EVIDENCE_MAP")
    seen_keys: set[str] = set()
    reqs: list[Requirement] = []
    for item in reqs_raw:
        if not isinstance(item, dict):
            raise HarnessError("INVALID_EVIDENCE_MAP")
        key = item.get("key")
        status = item.get("status")
        if (
            not _non_blank(key)
            or not _ID_PATTERN.fullmatch(key)
            or key in seen_keys
            or status not in _VALID_REQ_STATUSES
        ):
            raise HarnessError("INVALID_EVIDENCE_MAP")
        seen_keys.add(key)
        synth = item.get("synthesize", False)
        high_risk = item.get("high_risk", False)
        desc_ocr = item.get("descriptive_ocr", False)
        if type(synth) is not bool or type(high_risk) is not bool or type(desc_ocr) is not bool:
            raise HarnessError("INVALID_EVIDENCE_MAP")
        terms = _unique_strings(item.get("required_terms", []))
        deps = _unique_strings(item.get("depends_on", []))
        cits_raw = item.get("citations", [])
        if not isinstance(cits_raw, list):
            raise HarnessError("INVALID_EVIDENCE_MAP")
        cits = tuple(_decode_citation(c) for c in cits_raw)
        if len({(c.document, c.version, c.chunk) for c in cits}) != len(cits):
            raise HarnessError("INVALID_EVIDENCE_MAP")
        if status == "supported" and (not cits or not terms):
            raise HarnessError("INVALID_EVIDENCE_MAP")
        reqs.append(
            Requirement(
                key=key,
                status=status,
                citations=cits,
                synthesize=synth,
                high_risk=high_risk,
                depends_on=deps,
                required_terms=terms,
                descriptive_ocr=desc_ocr,
            )
        )
    requirements = tuple(reqs)
    if _has_cycle(requirements):
        raise HarnessError("INVALID_EVIDENCE_MAP")
    package = Package(revision=raw["assessment_id"], requirements=requirements)
    return (
        raw["request_id"],
        raw["attempt"],
        raw["question"],
        package,
        authoritative,
        complete,
    )
