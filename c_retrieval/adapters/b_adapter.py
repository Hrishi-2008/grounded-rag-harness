"""Thin SearchableKB adapter for Component B.

Component B's real Python interface is currently UNKNOWN. Every assumption about B's
call model, method names, filter payload, return item shapes, chunk fields, and errors
lives in `BAdapterAssumptions` and the three translation helpers immediately below it,
so adapting to B's actual implementation only changes this single file.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping

from ..kb import KBBackendError
from ..models import AccessFilter, Chunk, RankedChunk
from ..security import is_visible


# ============================================================================
# SINGLE ASSUMPTION BOUNDARY FOR COMPONENT B (edit ONLY here when B lands)
# ============================================================================
# Confirmed / assumed before Phase 2:
# 1. Execution model: UNKNOWN -> assumed synchronous Python method calls.
# 2. Search return shape: UNKNOWN -> assumed an ordered sequence (best-first) of
#    `(chunk_id, score)` 2-tuples, mappings with `"chunk_id"` and `"score"`, or
#    objects with `.chunk_id` and `.score` attributes.
# 3. Permission pushdown: REQUIRED -> B applies tenant + subject `access_control`
#    filtering inside the index before `top_k`. `get_chunks` also runs `is_visible`
#    as a fail-closed defense-in-depth check when chunk ACL fields are present.
# 4. Hierarchy metadata: UNKNOWN -> assumed stored on B's chunk records; missing
#    `parent_id` defaults to `None` and missing `section_path` defaults to `()`.
# 5. Shared schemas: NOT DECIDED -> `c_retrieval/contract.py` remains the local check.


def _default_format_filter(filt: AccessFilter) -> dict[str, Any]:
    """Assumed filter payload passed into Component B's index methods."""
    return {
        "tenant_id": filt.tenant_id,
        "subjects": frozenset(filt.subjects),
    }


def _default_parse_hit(raw_hit: Any, rank: int) -> RankedChunk:
    """Assumed conversion from one Component B search hit to RankedChunk."""
    if isinstance(raw_hit, RankedChunk):
        return RankedChunk(raw_hit.chunk_id, rank, float(raw_hit.score))
    if isinstance(raw_hit, tuple) and len(raw_hit) == 2:
        cid, score = raw_hit
        return RankedChunk(str(cid), rank, float(score))
    if isinstance(raw_hit, Mapping):
        return RankedChunk(str(raw_hit["chunk_id"]), int(raw_hit.get("rank", rank)), float(raw_hit["score"]))
    if hasattr(raw_hit, "chunk_id") and hasattr(raw_hit, "score"):
        hit_rank = getattr(raw_hit, "rank", rank)
        return RankedChunk(str(raw_hit.chunk_id), int(hit_rank), float(raw_hit.score))
    raise TypeError(f"Unsupported Component B search hit shape: {type(raw_hit)!r}")


def _field(raw: Any, name: str, default: Any = None, *, required: bool = False) -> Any:
    if isinstance(raw, Mapping):
        if required and name not in raw:
            raise KeyError(f"Missing required Component B chunk field: {name}")
        return raw.get(name, default)
    if required and not hasattr(raw, name):
        raise AttributeError(f"Missing required Component B chunk attribute: {name}")
    return getattr(raw, name, default)


def _default_parse_chunk(raw: Any) -> Chunk:
    """Assumed conversion from one Component B chunk record to C's Chunk model.

    Fail-closed on permissions: if `access_control` is missing or empty, it becomes
    an empty `frozenset()`, which `is_visible` treats as visible to nobody.
    """
    if isinstance(raw, Chunk):
        return raw
    section_raw = _field(raw, "section_path", ())
    acl_raw = _field(raw, "access_control", ())
    meta_raw = _field(raw, "metadata", None)
    prov_raw = _field(raw, "provenance", None)
    return Chunk(
        chunk_id=str(_field(raw, "chunk_id", required=True)),
        document_id=str(_field(raw, "document_id", required=True)),
        document_version=str(_field(raw, "document_version", "v1")),
        text=str(_field(raw, "text", required=True)),
        page_number=int(_field(raw, "page_number", 1)),
        parent_id=_field(raw, "parent_id", None),
        section_path=tuple(section_raw) if section_raw is not None else (),
        tenant_id=str(_field(raw, "tenant_id", "")),
        access_control=frozenset(acl_raw) if acl_raw is not None else frozenset(),
        metadata=dict(meta_raw) if meta_raw is not None else {},
        provenance=dict(prov_raw) if prov_raw is not None else {"source_type": "unknown"},
    )


@dataclass(frozen=True)
class BAdapterAssumptions:
    """Centralized configuration for all Component B interface assumptions."""
    keyword_method: str = "keyword_search"
    vector_method: str = "vector_search"
    get_chunks_method: str = "get_chunks"
    format_filter: Callable[[AccessFilter], Any] = _default_format_filter
    parse_hit: Callable[[Any, int], RankedChunk] = _default_parse_hit
    parse_chunk: Callable[[Any], Chunk] = _default_parse_chunk


# ============================================================================
# THIN SearchableKB ADAPTER
# ============================================================================


class ComponentBAdapter:
    """Wraps Component B's concrete backend object to satisfy `SearchableKB`."""

    def __init__(self, backend: Any, assumptions: BAdapterAssumptions = BAdapterAssumptions()):
        self._backend = backend
        self.assumptions = assumptions

    def _call(self, method_name: str, *args: Any) -> Any:
        try:
            fn = getattr(self._backend, method_name)
            return fn(*args)
        except KBBackendError:
            raise
        except Exception as exc:
            raise KBBackendError(f"Component B `{method_name}` failed: {exc}") from exc

    def _normalize_hits(self, raw_hits: Iterable[Any], top_k: int) -> list[RankedChunk]:
        try:
            out: list[RankedChunk] = []
            for idx, item in enumerate(raw_hits):
                if idx >= top_k:
                    break
                out.append(self.assumptions.parse_hit(item, idx + 1))
            return out
        except Exception as exc:
            raise KBBackendError(f"Invalid Component B search hit payload: {exc}") from exc

    def keyword_search(self, query: str, filt: AccessFilter, top_k: int) -> list[RankedChunk]:
        b_filter = self.assumptions.format_filter(filt)
        raw_hits = self._call(self.assumptions.keyword_method, query, b_filter, top_k)
        return self._normalize_hits(raw_hits, top_k)

    def vector_search(self, query: str, filt: AccessFilter, top_k: int) -> list[RankedChunk]:
        b_filter = self.assumptions.format_filter(filt)
        raw_hits = self._call(self.assumptions.vector_method, query, b_filter, top_k)
        return self._normalize_hits(raw_hits, top_k)

    def get_chunks(self, chunk_ids: list[str], filt: AccessFilter) -> dict[str, Chunk]:
        if not chunk_ids:
            return {}
        b_filter = self.assumptions.format_filter(filt)
        raw = self._call(self.assumptions.get_chunks_method, list(chunk_ids), b_filter)
        try:
            records = raw.values() if isinstance(raw, Mapping) else raw
            requested = set(chunk_ids)
            visible: dict[str, Chunk] = {}
            for item in records:
                chunk = self.assumptions.parse_chunk(item)
                # Fail-closed defense-in-depth: even though B filters inside the index,
                # never expose a record that violates tenant or subject visibility.
                if chunk.chunk_id in requested and is_visible(chunk, filt):
                    visible[chunk.chunk_id] = chunk
            return visible
        except Exception as exc:
            raise KBBackendError(f"Invalid Component B chunk record payload: {exc}") from exc
