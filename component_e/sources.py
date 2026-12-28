"""Resolve citations against a trusted, current registry, never the model's copy."""

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from time import time
from typing import Any

from .contracts import HarnessError, Identity
from .controls import Controls
from .dispatch import bounded
from .rails import Rails

KINDS = {
    "pdf": "page",
    "txt": "lines",
    "docx": "paragraphs",
    "csv": "rows",
    "html": "html_element",
}


@dataclass(frozen=True)
class Anchor:
    block_id: str
    kind: str
    start: int | None = None
    end: int | None = None
    ref: str | None = None
    heading_path: tuple[str, ...] = ()

    def validate(self, format_name: str, page: int | None, rails: Rails) -> None:
        if self.kind != KINDS.get(format_name) or not re.fullmatch(
            r"[\w.:-]{1,128}", self.block_id
        ):
            raise HarnessError("INVALID_LOCATION")
        rails.check(self.block_id)
        for title in self.heading_path:
            rails.check(title)
        if self.kind == "html_element":
            if self.start is not None or self.end is not None or not self.ref:
                raise HarnessError("INVALID_LOCATION")
            rails.check(self.ref)
        elif (
            type(self.start) is not int
            or type(self.end) is not int
            or not 1 <= self.start <= self.end
            or self.ref is not None
            or (self.kind == "page" and not self.start == self.end == page)
        ):
            raise HarnessError("INVALID_LOCATION")


@dataclass(frozen=True)
class Source:
    chunk: str
    document: str
    version: str
    page: int | None
    text: str
    tenant: str
    subjects: frozenset[str]
    classification: str
    cell: str | None = None
    source_type: str = "pdf"
    anchors: tuple[Anchor, ...] = ()
    representation_id: str | None = None
    content_hash: str | None = None
    policy_version: str | None = None
    visibility: str | None = None
    extraction_method: str = "native"
    warnings: tuple[str, ...] = ()
    complete: bool = True
    active: bool = True
    expires_at: float | None = None
    provenance: str | None = None
    page_label: str | None = None
    authorization_revision: str | None = None
    principal: str | None = None
    origin: str | None = None
    table_answer: str | None = None
    protected_hash: str | None = None
    approved_spans: tuple[tuple[int, int], ...] = ()

    def span(self, start: int, end: int) -> str:
        if (
            type(start) is not int
            or type(end) is not int
            or not 0 <= start < end <= len(self.text)
        ):
            raise HarnessError("INVALID_OFFSET")
        part = self.text[start:end]
        if start == 0 and end == len(self.text):
            return part
        if self.cell or not self.representation_id or not part.strip():
            raise HarnessError("INVALID_OFFSET")
        before = self.text[:start].rstrip()
        after = self.text[end:].lstrip()
        # Non-sentence excerpts require a trusted, self-contained span mapping.
        if (start, end) not in self.approved_spans and (
            (before and before[-1] not in ".!?।")
            or (after and part[-1] not in ".!?।")
            or len(self.anchors) > 1
        ):
            raise HarnessError("INCOMPLETE_CONTEXT")
        if re.search(
            r"(?i)\b(?:except\w*|unless|only|subject to|however|provided|excluding|if|not|but|restrictions?|conditions?|does not apply|without|limited to|before|after)\b",
            before + " " + after,
        ):
            raise HarnessError("INCOMPLETE_CONTEXT")
        return part

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.text.encode()).hexdigest()

    def citation(self, start: int = 0, end: int | None = None) -> "Citation":
        end = len(self.text) if end is None else end
        part = self.span(start, end)
        # Legacy PDF records have no representation or policy fields.
        binding = None
        if (
            self.anchors
            or self.authorization_revision
            or self.principal
            or self.origin
            or self.table_answer
            or self.protected_hash
            or self.approved_spans
            or self.page_label
            or self.expires_at is not None
            or self.representation_id
            or self.policy_version
            or self.cell
            or self.provenance
            or self.content_hash
            or self.visibility
            or self.warnings
            or self.extraction_method != "native"
            or not self.complete
            or self.classification != "public"
        ):
            data = asdict(self)

            data["subjects"] = sorted(self.subjects)
            binding = hashlib.sha256(
                json.dumps(data, sort_keys=True).encode()
            ).hexdigest()
        return Citation(
            self.chunk,
            self.document,
            self.version,
            self.page,
            self.digest,
            start,
            end,
            self.cell,
            self.source_type,
            self.anchors,
            self.representation_id,
            binding,
            self.page_label,
            hashlib.sha256(part.encode()).hexdigest() if part != self.text else None,
            self.authorization_revision,
            self.policy_version,
        )


@dataclass(frozen=True)
class Citation:
    chunk: str
    document: str
    version: str
    page: int | None
    digest: str
    start: int
    end: int
    cell: str | None = None
    source_type: str = "pdf"
    anchors: tuple[Anchor, ...] = ()
    representation_id: str | None = None
    binding: str | None = None
    page_label: str | None = None
    span_digest: str | None = None
    authorization_revision: str | None = None
    policy_version: str | None = None

    @classmethod
    def read(cls, data: dict[str, Any]) -> "Citation":
        return cls(
            **{
                **data,
                "anchors": tuple(
                    Anchor(**{**a, "heading_path": tuple(a["heading_path"])})
                    for a in data.get("anchors", ())
                ),
            }
        )


Resolver = Callable[[Identity, str], Source | None]


@dataclass(frozen=True)
class BatchRegistry:
    fetch: Callable[[Identity, tuple[str, ...]], dict[str, Source]]

    def __call__(self, identity: Identity, chunk: str) -> Source | None:
        return self.fetch(identity, (chunk,)).get(chunk)


def batch(
    identity: Identity,
    refs: tuple[Citation, ...],
    lookup: Resolver,
    controls: Controls | None = None,
) -> dict[str, Source] | None:
    if not isinstance(lookup, BatchRegistry) or not refs:
        return None
    keys = tuple(dict.fromkeys(c.chunk for c in refs))
    if len(keys) > 128 or any(not re.fullmatch(r"[\w.:-]{1,128}", key) for key in keys):
        raise HarnessError("INVALID_REFERENCE")
    result = bounded(lambda: lookup.fetch(identity, keys), controls, 1000)
    if not isinstance(result, dict) or set(result) != set(keys):
        raise HarnessError("SOURCE_UNAVAILABLE")
    return result


def resolve(
    identity: Identity,
    ref: Citation,
    lookup: Resolver,
    rails: Rails,
    controls: Controls | None = None,
    rows: dict[str, Source] | None = None,
) -> Source:
    for field in (
        ref.chunk,
        ref.document,
        ref.version,
        ref.cell if ref.cell is not None else "none",
        ref.representation_id if ref.representation_id is not None else "none",
    ):
        if not re.fullmatch(r"[\w.:-]{1,128}", field):
            raise HarnessError("INVALID_REFERENCE")
        rails.check(field)
    try:
        source = (
            rows[ref.chunk]
            if rows is not None
            else bounded(lambda: lookup(identity, ref.chunk), controls, 1000)
        )
    except HarnessError:
        raise
    except Exception:  # noqa: BLE001 - registry failures always deny access
        raise HarnessError("SOURCE_UNAVAILABLE") from None
    if source:
        if source.expires_at is not None and source.expires_at <= time():
            raise HarnessError("AUTHORIZATION_EXPIRED")
        if source.authorization_revision != ref.authorization_revision or (
            source.principal is not None and source.principal != identity.user_id
        ):
            raise HarnessError("AUTHORIZATION_CHANGED")
        if source.policy_version != ref.policy_version:
            raise HarnessError("POLICY_CHANGED")
        if source.representation_id != ref.representation_id:
            raise HarnessError("STALE_REPRESENTATION")
        if source.authorization_revision is not None and not (
            source.representation_id
            and source.representation_id.strip()
            and source.policy_version
        ):
            raise HarnessError("STALE_REPRESENTATION")
        if source.page_label is not None:
            if source.page is None:
                raise HarnessError("INVALID_LOCATION")
            rails.check(source.page_label)
    if (
        not source
        or source.active is not True
        or source.tenant != identity.tenant_id
        or not identity.subjects.intersection(source.subjects)
        or not isinstance(source.classification, str)
        or not source.classification.strip()
        or (source.anchors and (source.expires_at is None or not source.content_hash))
        or (source.source_type == "csv" and not source.cell)
        or (
            source.content_hash is not None
            and not re.fullmatch("sha256:[0-9a-f]{64}", source.content_hash)
        )
        or (
            source.expires_at is not None
            and not time() < source.expires_at < float("inf")
        )
        or source.extraction_method not in ("native", "ocr", "mixed")
        or source.source_type not in KINDS
        or (
            source.source_type == "pdf"
            and (type(source.page) is not int or source.page < 1)
        )
        or (source.source_type != "pdf" and source.page is not None)
        or (source.source_type != "pdf" and not source.anchors)
        or (
            source.anchors
            and (not source.representation_id or not source.policy_version)
        )
        or (
            source.cell is not None
            and (
                not source.anchors
                or not source.provenance
                or not re.fullmatch(r"[\w.-]+:r[1-9]\d*:c[1-9]\d*", source.cell)
            )
        )
        or type(ref.page) is not type(source.page)
        or type(ref.start) is not int
        or type(ref.end) is not int
        or not isinstance(source.text, str)
        or len(source.text) > 131072
        or ref != source.citation(ref.start, ref.end)
    ):
        raise HarnessError("SOURCE_UNAVAILABLE")
    if len({a.block_id for a in ref.anchors}) != len(ref.anchors):
        raise HarnessError("INVALID_LOCATION")
    for anchor in ref.anchors:
        anchor.validate(ref.source_type, ref.page, rails)
    rails.evidence(source.text)
    return source
