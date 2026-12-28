"""Translate B's search facade into C's SearchableKB protocol.

The legacy injected-backend interface remains available for explicit legacy callers.
The real facade and its contracts are imported lazily so standalone C remains usable.
"""
from __future__ import annotations

import hashlib
import importlib
import math
import time
from collections import defaultdict
from typing import Any

from ..kb import KBBackendError
from ..models import AccessFilter, Chunk, RankedChunk
from .legacy_b_adapter import BAdapterAssumptions, ComponentBAdapter as LegacyAdapter

_FACADE_REQUIRED = ("keyword_search", "vector_search_text", "get_chunks")
_LEGACY_REQUIRED = ("keyword_search", "vector_search", "get_chunks")


def _has_all(obj: Any, names: tuple[str, ...]) -> bool:
    return all(callable(getattr(obj, n, None)) for n in names)


def _is_facade_object(obj: Any) -> bool:
    name = str(getattr(obj, "__name__", ""))
    if name == "component_b.facade" or name.startswith("component_b.facade."):
        return True
    return _has_all(obj, _FACADE_REQUIRED)


def _is_legacy_object(obj: Any, assumptions: BAdapterAssumptions | None = None) -> bool:
    if assumptions is not None:
        required = (
            assumptions.keyword_method,
            assumptions.vector_method,
            assumptions.get_chunks_method,
        )
    else:
        required = _LEGACY_REQUIRED
    return _has_all(obj, required) and not callable(
        getattr(obj, "vector_search_text", None)
    )


def _extract_error_meta(exc: Exception, default_code: str = "backend_failure") -> tuple[str, str, bool]:
    """Extract safe structured (code, message, retryable) from BException-like errors."""
    err = getattr(exc, "error", None)
    if err is not None:
        code = getattr(err, "error_code", None)
        retryable = getattr(err, "retryable", True)
        msg = getattr(err, "message", None)
        if code is not None and isinstance(retryable, bool):
            return str(code), str(msg or f"Component B error ({code})"), retryable
    code = getattr(exc, "error_code", None) or getattr(exc, "code", None) or default_code
    retryable = getattr(exc, "retryable", True)
    if not isinstance(retryable, bool):
        retryable = True
    return str(code), str(exc) or f"Component B error ({code})", retryable


class ComponentBAdapter:
    """Use B's public facade by default, or an explicitly supplied legacy backend.

    C's platform subjects must already be B's canonical principal strings.
    No principal values are inferred from the query or rewritten here.
    """

    def __init__(
        self,
        backend: Any = None,
        assumptions: BAdapterAssumptions | None = None,
        *,
        facade: Any = None,
    ):
        self._legacy = None
        if facade is not None:
            if assumptions is not None:
                raise ValueError("Legacy assumptions cannot be used with the B facade")
            if not _has_all(facade, _FACADE_REQUIRED):
                raise TypeError(
                    "Injected B facade must provide callable keyword_search, "
                    "vector_search_text, and get_chunks"
                )
            self._facade = facade
            self._contracts = importlib.import_module("component_b.contracts")
            return

        if backend is None:
            if assumptions is not None:
                raise ValueError("Legacy assumptions cannot be used with the B facade")
            self._facade = importlib.import_module("component_b.facade.search")
            self._contracts = importlib.import_module("component_b.contracts")
            return

        if _is_facade_object(backend):
            if assumptions is not None:
                raise ValueError("Legacy assumptions cannot be used with the B facade")
            if not _has_all(backend, _FACADE_REQUIRED):
                raise TypeError(
                    "Injected B facade module/package is missing required search functions"
                )
            self._facade = backend
            self._contracts = importlib.import_module("component_b.contracts")
            return

        if _is_legacy_object(backend, assumptions):
            self._legacy = LegacyAdapter(backend, assumptions or BAdapterAssumptions())
            return

        raise TypeError(
            f"Unsupported backend {type(backend)!r}: expected Component B facade "
            "(component_b.facade / keyword_search + vector_search_text + get_chunks) "
            "or a legacy SearchableKB (keyword_search + vector_search + get_chunks)"
        )

    def _remaining_ms(self, filt: AccessFilter) -> int:
        if not filt.request_id or type(filt.deadline_ms) is not int or filt.deadline_ms <= 0:
            raise KBBackendError(
                "B facade requires C request identity and positive integer deadline",
                code="invalid_request",
                retryable=False,
            )
        remaining = filt.deadline_ms
        if filt.started_at is not None:
            remaining -= int((time.perf_counter() - filt.started_at) * 1000)
        if remaining <= 0:
            raise KBBackendError(
                "B search deadline exceeded",
                code="backend_timeout",
                retryable=True,
            )
        return remaining

    def _context(self, filt: AccessFilter):
        remaining = self._remaining_ms(filt)
        return self._contracts.SearchContext(
            tenant_id=filt.tenant_id,
            principals=sorted(filt.subjects),
            request_id=filt.request_id,
            trace_id=filt.trace_id,
            deadline_ms=remaining,
        )

    def _call(self, name: str, *args, channel: str | None = None, **kwargs):
        try:
            return getattr(self._facade, name)(*args, **kwargs)
        except KBBackendError:
            raise
        except Exception as exc:
            code, msg, retryable = _extract_error_meta(exc)
            raise KBBackendError(
                f"Component B {name} failed: {msg}",
                code=code,
                retryable=retryable,
                channel=channel or name,
            ) from exc

    def _search(self, query: str, filt: AccessFilter, k: int, kind: str) -> list[RankedChunk]:
        try:
            ctx = self._context(filt)
            request = self._contracts.SearchRequest(context=ctx, query_text=query, k=k)
            name = "keyword_search" if kind == "keyword" else "vector_search_text"
            raw_response = self._call(
                name,
                request.context,
                request.query_text,
                request.k,
                request.filters,
                channel=kind,
            )
            response = self._contracts.SearchResponse.model_validate(raw_response)
            if response.status == "error" or response.error is not None:
                err = response.error
                if err is not None:
                    raise KBBackendError(
                        str(err.message) or f"Component B {kind} search failed",
                        code=str(err.error_code),
                        retryable=bool(err.retryable),
                        channel=kind,
                    )
                raise KBBackendError(
                    f"Component B returned an error status for {kind} search",
                    code="backend_failure",
                    retryable=True,
                    channel=kind,
                )
            if (
                response.request_id != request.context.request_id
                or response.search_type != kind
                or response.status != "ok"
                or response.returned != len(response.results)
                or len(response.results) > k
            ):
                raise KBBackendError(
                    "Component B returned an inconsistent search response",
                    code="invalid_backend_response",
                    retryable=False,
                    channel=kind,
                )
            hits = []
            for result in response.results:
                if not math.isfinite(result.score) or result.rank < 1:
                    raise KBBackendError(
                        "Component B returned an invalid search score or rank",
                        code="invalid_backend_response",
                        retryable=False,
                        channel=kind,
                    )
                c = result.chunk
                hits.append(
                    RankedChunk(
                        chunk_id=c.chunk_id,
                        rank=result.rank,
                        score=result.score,
                        document_id=c.document_id,
                        document_version=c.document_version,
                        generation_id=c.generation_id,
                    )
                )
            return hits
        except KBBackendError:
            raise
        except Exception as exc:
            code, msg, retryable = _extract_error_meta(exc, default_code="invalid_backend_response")
            raise KBBackendError(
                f"Invalid Component B search response or request: {msg}",
                code=code,
                retryable=retryable,
                channel=kind,
            ) from exc

    def keyword_search(self, query: str, filt: AccessFilter, top_k: int) -> list[RankedChunk]:
        if self._legacy:
            return self._legacy.keyword_search(query, filt, top_k)
        return self._search(query, filt, top_k, "keyword")

    def vector_search(self, query: str, filt: AccessFilter, top_k: int) -> list[RankedChunk]:
        if self._legacy:
            return self._legacy.vector_search(query, filt, top_k)
        return self._search(query, filt, top_k, "vector")

    @staticmethod
    def _chunk(record, origin=None) -> Chunk:
        meta = record.metadata.model_dump(mode="json")
        locator = record.locator.model_dump(mode="json") if record.locator else None
        blocks = list(origin.source_block_ids if origin else record.metadata.source_block_ids)
        segments = (
            [s.model_dump(mode="json") if hasattr(s, "model_dump") else dict(s) for s in origin.segments]
            if origin
            else []
        )
        # A single page/block must not imply that a multi-page/block chunk has one.
        page = record.page_start if record.page_start == record.page_end else None
        details = {
            "generation_id": record.generation_id,
            "embedding_version": record.embedding_version,
            "page_start": record.page_start,
            "page_end": record.page_end,
            "char_start": record.char_start,
            "char_end": record.char_end,
            "source_block_ids": blocks,
            "locator": locator,
            "origin": origin.model_dump(mode="json") if origin else None,
            "exact_digest": origin.exact_digest if origin else None,
            "text_hash": origin.text_hash if origin else record.text_hash,
            "representation_id": origin.representation_id if origin else None,
        }
        return Chunk(
            chunk_id=record.chunk_id,
            document_id=record.document_id,
            document_version=record.document_version,
            text=record.text,
            page_number=page,
            parent_id=record.parent_id or None,
            section_path=tuple(record.section_path),
            tenant_id=record.tenant_id,
            access_control=frozenset(record.metadata.access_control),
            metadata=meta,
            provenance={"component_b": details},
            block_id=blocks[0] if len(blocks) == 1 else None,
            location=locator,
            generation_id=record.generation_id,
            representation_id=origin.representation_id if origin else None,
            exact_digest=origin.exact_digest if origin else None,
            text_hash=origin.text_hash if origin else record.text_hash,
            page_start=record.page_start,
            page_end=record.page_end,
            char_start=record.char_start,
            char_end=record.char_end,
            source_block_ids=tuple(blocks),
            segments=tuple(segments),
        )

    def get_chunks(self, chunk_ids: list[str], filt: AccessFilter) -> dict[str, Chunk]:
        if self._legacy:
            return self._legacy.get_chunks(chunk_ids, filt)
        if not chunk_ids:
            return {}
        try:
            records = []
            ids = list(dict.fromkeys(chunk_ids))
            for start in range(0, len(ids), 200):
                ctx = self._context(filt)  # recalculate deadline before each batch
                raw = self._call("get_chunks", ctx, ids[start : start + 200], channel="get_chunks")
                if not isinstance(raw, list):
                    raise ValueError("Expected a list of B chunk records")
                records.extend(self._contracts.ChunkRecord.model_validate(r) for r in raw)
            grouped = defaultdict(list)
            for r in records:
                if r.chunk_id not in ids:
                    raise ValueError("Unexpected chunk identifier")
                grouped[(r.document_id, r.document_version, r.generation_id)].append(r.chunk_id)
            origins = {}
            refs = [
                self._contracts.RevisionRef(
                    document_id=d, document_version=v, generation_id=g, chunk_ids=c[i : i + 200]
                )
                for (d, v, g), c in grouped.items()
                for i in range(0, len(c), 200)
            ]
            for start in range(0, len(refs), 50):
                ctx = self._context(filt)  # recalculate deadline before each origin lookup
                response = self._contracts.RevisionLookupResponse.model_validate(
                    self._call(
                        "lookup_by_revision",
                        ctx,
                        refs[start : start + 50],
                        channel="lookup_by_revision",
                    )
                )
                if response.request_id != ctx.request_id:
                    raise ValueError("Unexpected lookup request identifier")
                for item in response.items:
                    for pair in item.chunks:
                        r, origin = pair.chunk, pair.origin
                        key = (r.document_id, r.document_version, r.generation_id, r.chunk_id)
                        if origin.chunk_id != r.chunk_id or origin.generation_id != r.generation_id:
                            raise ValueError("Inconsistent origin identity")
                        digest = "sha256:" + hashlib.sha256(r.text.encode("utf-8")).hexdigest()
                        if origin.exact_digest != digest:
                            raise ValueError("Origin digest does not match chunk text")
                        if key in origins and origins[key] != (r, origin):
                            raise ValueError("Conflicting origin records")
                        origins[key] = (r, origin)
            out = {}
            for r in records:
                key = (r.document_id, r.document_version, r.generation_id, r.chunk_id)
                found = origins.get(key)
                if found and found[0] != r:
                    raise ValueError("Chunk changed during origin lookup")
                if r.chunk_id in out:
                    raise ValueError("Duplicate chunk identifier in B lookup")
                out[r.chunk_id] = self._chunk(r, found[1] if found else None)
            return out
        except KBBackendError:
            raise
        except Exception as exc:
            code, msg, retryable = _extract_error_meta(exc, default_code="invalid_backend_response")
            raise KBBackendError(
                f"Invalid Component B chunk or origin response: {msg}",
                code=code,
                retryable=retryable,
                channel="get_chunks",
            ) from exc

    def visible_parent_ids(self, chunks: dict[str, Chunk], filt: AccessFilter) -> set[str]:
        if self._legacy:
            parent_ids = list(dict.fromkeys(c.parent_id for c in chunks.values() if c.parent_id))
            return set(self._legacy.get_chunks(parent_ids, filt)) if parent_ids else set()
        visible: set[str] = set()
        checked: set[tuple[str, str, str]] = set()
        for child in chunks.values():
            if not child.parent_id:
                continue
            key = (child.document_id, child.document_version, child.parent_id)
            if key in checked:
                continue  # C-R06: avoid duplicate get_parent calls for sibling chunks
            checked.add(key)
            ctx = self._context(filt)  # C-R05: recalculate remaining deadline before each call
            parent = self._call("get_parent", ctx, child.chunk_id, channel="get_parent")
            if parent is not None:
                parent = self._contracts.ParentChunk.model_validate(parent)
                if (parent.parent_id, parent.document_id, parent.document_version) != (
                    child.parent_id,
                    child.document_id,
                    child.document_version,
                ):
                    raise KBBackendError(
                        "Inconsistent Component B parent identity",
                        code="version_mismatch",
                        retryable=True,
                        channel="get_parent",
                    )
                visible.add(parent.parent_id)
        return visible
