"""Adapter for Component B's lookup_by_revision (component-b.lookup.v1) and ChunkOrigin (component-b.chunk-origin.v1)."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from .contracts import HarnessError, Identity, require_canonical_principals
from .ingestion import Grant
from .sources import KINDS, Anchor, Source

LOOKUP_SCHEMA_VERSION = "component-b.lookup.v1"
ORIGIN_SCHEMA_VERSION = "component-b.chunk-origin.v1"
SHA256_PREFIX = "sha256:"


def _field(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _exact_sha256(text: str) -> str:
    return SHA256_PREFIX + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _locator_to_anchor(
    block_id: str,
    locator: Any,
    heading_path: tuple[str, ...],
) -> Anchor:
    kind = _field(locator, "kind")
    if not isinstance(block_id, str) or not block_id.strip() or not isinstance(kind, str):
        raise HarnessError("INVALID_LOCATION")
    if kind == "html_element":
        ref = _field(locator, "ref")
        if not isinstance(ref, str) or not ref.strip():
            raise HarnessError("INVALID_LOCATION")
        return Anchor(block_id=block_id, kind=kind, ref=ref, heading_path=heading_path)
    start = _field(locator, "start")
    end = _field(locator, "end")
    if type(start) is not int or type(end) is not int or not 1 <= start <= end:
        raise HarnessError("INVALID_LOCATION")
    return Anchor(
        block_id=block_id,
        kind=kind,
        start=start,
        end=end,
        heading_path=heading_path,
    )


def _infer_source_type(segments: list[Any], page_start: int | None) -> str:
    for seg in segments:
        kind = _field(seg, "kind")
        if kind == "cell":
            return "csv" if page_start is None else "pdf"
        if kind == "text":
            loc = _field(seg, "locator")
            loc_kind = _field(loc, "kind")
            for fmt, expected in KINDS.items():
                if loc_kind == expected:
                    return fmt
    return "pdf" if page_start is not None else "txt"


def lookup_chunk_to_source(
    chunk: Any,
    origin: Any,
    grant: Grant,
    identity: Identity,
    *,
    expected_document_id: str | None = None,
    expected_document_version: str | None = None,
    expected_generation_id: str | None = None,
    canonical_principals: bool = True,
) -> Source:
    """Validate and translate a Component B (ChunkRecord, ChunkOrigin) pair into a Source.

    Verifies exact UTF-8 SHA-256 digest (never normalized text_hash), contiguous
    Unicode code-point segments, tenant and principal intersection, representation
    and generation consistency, and excludes rendered segments from approved spans.
    """
    if canonical_principals:
        require_canonical_principals(identity.subjects)
    if _field(origin, "schema_version") != ORIGIN_SCHEMA_VERSION:
        raise HarnessError("STALE_REPRESENTATION")
    if _field(origin, "offset_unit") != "unicode_code_point":
        raise HarnessError("INVALID_OFFSET")

    chunk_id = _field(chunk, "chunk_id")
    doc_id = _field(chunk, "document_id")
    doc_version = _field(chunk, "document_version")
    generation_id = _field(chunk, "generation_id")
    tenant_id = _field(chunk, "tenant_id")
    text = _field(chunk, "text")
    metadata = _field(chunk, "metadata") or {}
    access_control = _field(metadata, "access_control") or ()

    if (
        not isinstance(chunk_id, str)
        or not chunk_id.strip()
        or not isinstance(doc_id, str)
        or not doc_id.strip()
        or not isinstance(doc_version, str)
        or not doc_version.strip()
        or not isinstance(generation_id, str)
        or not generation_id.strip()
        or not isinstance(text, str)
    ):
        raise HarnessError("SOURCE_UNAVAILABLE")

    if (
        (expected_document_id is not None and doc_id != expected_document_id)
        or (expected_document_version is not None and doc_version != expected_document_version)
        or (expected_generation_id is not None and generation_id != expected_generation_id)
    ):
        raise HarnessError("STALE_REPRESENTATION")

    if tenant_id != identity.tenant_id:
        raise HarnessError("SOURCE_UNAVAILABLE")

    chunk_principals = frozenset(access_control)
    if not chunk_principals:
        raise HarnessError("SOURCE_UNAVAILABLE")
    if canonical_principals:
        require_canonical_principals(chunk_principals)
    if not identity.subjects.intersection(chunk_principals):
        raise HarnessError("SOURCE_UNAVAILABLE")
    if not grant.subjects.intersection(chunk_principals):
        raise HarnessError("AUTHORIZATION_CHANGED")

    if _field(origin, "chunk_id") != chunk_id or _field(origin, "generation_id") != generation_id:
        raise HarnessError("STALE_REPRESENTATION")

    rep_id = _field(origin, "representation_id")
    if rep_id is not None and rep_id != grant.representation_id:
        raise HarnessError("STALE_REPRESENTATION")
    effective_rep = rep_id or grant.representation_id
    if not isinstance(effective_rep, str) or not effective_rep.strip():
        raise HarnessError("STALE_REPRESENTATION")

    exact_digest = _field(origin, "exact_digest")
    if not isinstance(exact_digest, str) or exact_digest != _exact_sha256(text):
        raise HarnessError("STALE_CHUNK")

    segments = list(_field(origin, "segments") or ())
    if not segments:
        raise HarnessError("INVALID_LOCATION")
    pos = 0
    approved_spans: list[tuple[int, int]] = []
    anchors_by_id: dict[str, Anchor] = {}
    cell_id: str | None = None
    cell_count = 0
    heading_path = tuple(_field(origin, "heading_path") or ())

    for seg in segments:
        kind = _field(seg, "kind")
        c_start = _field(seg, "chunk_start")
        c_end = _field(seg, "chunk_end")
        if (
            type(c_start) is not int
            or type(c_end) is not int
            or c_start != pos
            or c_end <= c_start
            or c_end > len(text)
        ):
            raise HarnessError("INVALID_OFFSET")
        pos = c_end
        if kind == "rendered":
            # B-generated headers/separators are never citable source spans.
            continue
        if kind == "text":
            b_start = _field(seg, "block_start")
            b_end = _field(seg, "block_end")
            if (
                type(b_start) is not int
                or type(b_end) is not int
                or b_start < 0
                or b_end - b_start != c_end - c_start
            ):
                raise HarnessError("INVALID_OFFSET")
            block_id = _field(seg, "block_id")
            locator = _field(seg, "locator")
            anchor = _locator_to_anchor(block_id, locator, heading_path)
            anchors_by_id.setdefault(anchor.block_id, anchor)
            approved_spans.append((c_start, c_end))
        elif kind == "cell":
            table_id = _field(seg, "table_id")
            row_index = _field(seg, "row_index")
            col_index = _field(seg, "column_index")
            if (
                not isinstance(table_id, str)
                or not table_id.strip()
                or type(row_index) is not int
                or row_index < 0
                or type(col_index) is not int
                or col_index < 0
            ):
                raise HarnessError("INVALID_CELL")
            cell_count += 1
            candidate = f"{table_id}:r{row_index + 1}:c{col_index + 1}"
            if cell_id is None:
                cell_id = candidate
            elif cell_id != candidate:
                cell_id = None  # ambiguous multi-cell chunk cannot claim a single cell
            locator = _field(seg, "locator")
            block_id = f"{table_id}-r{row_index + 1}-c{col_index + 1}"
            anchor = _locator_to_anchor(block_id, locator, heading_path)
            anchors_by_id.setdefault(anchor.block_id, anchor)
            approved_spans.append((c_start, c_end))
        else:
            raise HarnessError("INVALID_LOCATION")

    if pos != len(text):
        raise HarnessError("INVALID_OFFSET")
    if cell_count > 1 and cell_id is None:
        raise HarnessError("AMBIGUOUS_CELL")

    page_start = _field(chunk, "page_start")
    page_end = _field(chunk, "page_end")
    if page_start is not None and (type(page_start) is not int or page_start < 1):
        raise HarnessError("INVALID_LOCATION")
    if page_end is not None and (type(page_end) is not int or page_end < 1):
        raise HarnessError("INVALID_LOCATION")
    if page_start is not None and page_end is not None and page_start != page_end:
        raise HarnessError("INVALID_LOCATION")

    source_type = _infer_source_type(segments, page_start)
    # Non-PDF sources must carry page=None per SC-05.
    page = page_start if source_type == "pdf" else None
    if source_type == "pdf" and (type(page) is not int or page < 1):
        raise HarnessError("INVALID_LOCATION")

    effective_subjects = chunk_principals & grant.subjects
    provenance = _exact_sha256(f"{doc_id}|{doc_version}|{generation_id}|{effective_rep}")

    return Source(
        chunk=chunk_id,
        document=doc_id,
        version=doc_version,
        page=page,
        text=text,
        tenant=tenant_id,
        subjects=effective_subjects,
        classification=grant.classification,
        cell=cell_id,
        source_type=source_type,
        anchors=tuple(anchors_by_id.values()),
        representation_id=effective_rep,
        content_hash=exact_digest,
        policy_version=grant.policy_version,
        active=grant.active,
        expires_at=grant.expires_at,
        provenance=provenance,
        authorization_revision=grant.authorization_revision,
        principal=grant.principal,
        origin=grant.origin or generation_id,
        protected_hash=exact_digest,
        approved_spans=tuple(approved_spans),
    )


@dataclass(frozen=True)
class RevisionRefSpec:
    """Reference to one exact Component B revision requested for revalidation."""

    document_id: str
    document_version: str
    generation_id: str
    chunk_ids: tuple[str, ...] | None = None


@dataclass(frozen=True)
class RevisionLookupAdapter:
    """Adapts Component B's lookup_by_revision callable into Component E's Resolver protocol."""

    lookup_fn: Callable[[dict[str, Any], list[dict[str, Any]]], Any]
    ref_for: Callable[[Identity, str], RevisionRefSpec | None]
    grant_for: Callable[[Identity, str, Any, Any], Grant | None]
    request_id_for: Callable[[], str]
    deadline_ms: int = 1000
    canonical_principals: bool = True

    def __call__(self, identity: Identity, chunk_id: str) -> Source | None:
        if self.canonical_principals:
            require_canonical_principals(identity.subjects)
        ref = self.ref_for(identity, chunk_id)
        if ref is None:
            return None
        request_id = self.request_id_for()
        ctx = {
            "tenant_id": identity.tenant_id,
            "principals": sorted(identity.subjects),
            "request_id": request_id,
            "deadline_ms": self.deadline_ms,
        }
        items = [
            {
                "document_id": ref.document_id,
                "document_version": ref.document_version,
                "generation_id": ref.generation_id,
                "chunk_ids": [chunk_id],
            }
        ]
        response = self.lookup_fn(ctx, items)
        if (
            _field(response, "schema_version") != LOOKUP_SCHEMA_VERSION
            or _field(response, "request_id") != request_id
        ):
            raise HarnessError("SOURCE_UNAVAILABLE")
        found_items = list(_field(response, "items") or ())
        if not found_items:
            return None
        if len(found_items) != 1:
            raise HarnessError("SOURCE_UNAVAILABLE")
        entry = found_items[0]
        chunks = list(_field(entry, "chunks") or ())
        if len(chunks) != 1:
            return None
        pair = chunks[0]
        chunk = _field(pair, "chunk")
        origin = _field(pair, "origin")
        if chunk is None or origin is None:
            raise HarnessError("SOURCE_UNAVAILABLE")
        grant = self.grant_for(identity, chunk_id, chunk, origin)
        if grant is None:
            return None
        return lookup_chunk_to_source(
            chunk,
            origin,
            grant,
            identity,
            expected_document_id=ref.document_id,
            expected_document_version=ref.document_version,
            expected_generation_id=ref.generation_id,
            canonical_principals=self.canonical_principals,
        )
