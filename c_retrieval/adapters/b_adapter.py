"""Thin SearchableKB adapter for Component B.

Component B's real Python interface is currently UNKNOWN. Every assumption about B's
call model, method names, filter payload, return item shapes, chunk fields, and errors
lives in `BAdapterAssumptions` and the translation helpers immediately below it, so
adapting to B's actual implementation only changes this single file.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Callable, Iterable, Mapping, Optional

from ..kb import KBBackendError
from ..models import AccessFilter, Chunk, RankedChunk
from ..security import is_visible


# ============================================================================
# SINGLE ASSUMPTION BOUNDARY FOR COMPONENT B (edit ONLY here when B lands)
# ============================================================================
# Confirmed / assumed:
# 1. Execution model: UNKNOWN -> assumed synchronous Python method calls.
# 2. Search return shape: UNKNOWN -> assumed an ordered sequence (best-first) of
#    `(chunk_id, score)` 2-tuples, mappings with `"chunk_id"` and `"score"`, or
#    objects with `.chunk_id` and `.score` attributes.
# 3. Permission pushdown & group vocabulary (Component A alignment):
#    - B maps Component A's `access_context.allowed_groups` to `access_control`.
#    - Those group strings MUST match the platform's `Identity.subjects` vocabulary
#      (and `tenant_id` strings must match across A, B, and Platform).
#    - B applies tenant + subject `access_control` filtering inside the index before `top_k`.
#    - `get_chunks` also runs `is_visible` as fail-closed defense-in-depth (empty/missing
#      `access_control` is visible to nobody).
# 4. Citations & non-PDF positions (Component A v1.0 alignment):
#    - Only PDFs have `page_number` (`int >= 1`); DOCX, TXT, CSV, and HTML have
#      `page_number = None` (NEVER fabricated as page `1`).
#    - `block_id` (`str | None`) and `location` (`dict | None` matching Component A's
#      `Location`: `{"kind", "start", "end", "ref"}`) are passed straight through.
# 5. Hierarchy metadata: `parent_id` defaults to `None`; `section_path` defaults to `()`.
# 6. Shared schemas: `c_retrieval/contract.py` remains the local check until finalized.


def _default_format_filter(filt: AccessFilter) -> dict[str, Any]:
    """Assumed filter payload passed into Component B's index methods."""
    return {
        "tenant_id": filt.tenant_id,
        "subjects": frozenset(filt.subjects),
    }


def _finite_score(raw_score: Any) -> float:
    if isinstance(raw_score, bool):
        raise TypeError("Search score cannot be a boolean")
    val = float(raw_score)
    if not math.isfinite(val):
        raise ValueError(f"Search score must be finite, got {raw_score!r}")
    return val


def _positive_rank(raw_rank: Any) -> int:
    if isinstance(raw_rank, bool):
        raise TypeError("Search rank cannot be a boolean")
    val = int(raw_rank)
    if val < 1:
        raise ValueError(f"Search rank must be >= 1, got {raw_rank!r}")
    return val


def _default_parse_hit(raw_hit: Any, rank: int) -> RankedChunk:
    """Assumed conversion from one Component B search hit to RankedChunk."""
    if isinstance(raw_hit, RankedChunk):
        return RankedChunk(raw_hit.chunk_id, _positive_rank(rank), _finite_score(raw_hit.score))
    if isinstance(raw_hit, tuple) and len(raw_hit) == 2:
        cid, score = raw_hit
        return RankedChunk(str(cid), _positive_rank(rank), _finite_score(score))
    if isinstance(raw_hit, Mapping):
        return RankedChunk(
            str(raw_hit["chunk_id"]),
            _positive_rank(raw_hit.get("rank", rank)),
            _finite_score(raw_hit["score"]),
        )
    if hasattr(raw_hit, "chunk_id") and hasattr(raw_hit, "score"):
        hit_rank = getattr(raw_hit, "rank", rank)
        return RankedChunk(str(raw_hit.chunk_id), _positive_rank(hit_rank), _finite_score(raw_hit.score))
    raise TypeError(f"Unsupported Component B search hit shape: {type(raw_hit)!r}")


def _field(raw: Any, name: str, default: Any = None, *, required: bool = False) -> Any:
    if isinstance(raw, Mapping):
        if required and name not in raw:
            raise KeyError(f"Missing required Component B chunk field: {name}")
        return raw.get(name, default)
    if required and not hasattr(raw, name):
        raise AttributeError(f"Missing required Component B chunk attribute: {name}")
    return getattr(raw, name, default)


def _parse_optional_page_number(page_raw: Any) -> Optional[int]:
    """Preserves `None` for non-PDF chunks (DOCX, TXT, CSV, HTML); validates `int >= 1` for PDFs."""
    if page_raw is None:
        return None
    if isinstance(page_raw, bool):
        raise TypeError("page_number cannot be a boolean")
    page_num = int(page_raw)
    if page_num < 1:
        raise ValueError(f"page_number must be >= 1 when present, got {page_num}")
    return page_num


def _parse_optional_location(loc_raw: Any) -> Optional[dict[str, Any]]:
    """Normalizes Component A/B `location` (dict, Pydantic BaseModel, or attribute object) to a plain dict."""
    if loc_raw is None:
        return None
    if isinstance(loc_raw, Mapping):
        return dict(loc_raw)
    if hasattr(loc_raw, "model_dump") and callable(loc_raw.model_dump):
        return dict(loc_raw.model_dump())
    if hasattr(loc_raw, "kind"):
        return {
            "kind": getattr(loc_raw, "kind"),
            "start": getattr(loc_raw, "start", None),
            "end": getattr(loc_raw, "end", None),
            "ref": getattr(loc_raw, "ref", None),
        }
    raise TypeError(f"Unsupported location value: {type(loc_raw)!r}")


def _default_parse_chunk(raw: Any) -> Chunk:
    """Assumed conversion from one Component B chunk record to C's Chunk model.

    - Fail-closed on permissions: if `access_control` is missing or empty, it becomes
      an empty `frozenset()`, which `is_visible` treats as visible to nobody.
    - Non-paginated formats keep `page_number=None` (never defaulted to `1`) and pass
      `block_id` and `location` straight through.
    """
    if isinstance(raw, Chunk):
        return raw
    section_raw = _field(raw, "section_path", ())
    acl_raw = _field(raw, "access_control", ())
    meta_raw = _field(raw, "metadata", None)
    prov_raw = _field(raw, "provenance", None)
    block_raw = _field(raw, "block_id", None)
    if block_raw is not None:
        block_id = str(block_raw)
        if not block_id.strip():
            raise ValueError("block_id cannot be blank when provided")
    else:
        block_id = None

    return Chunk(
        chunk_id=str(_field(raw, "chunk_id", required=True)),
        document_id=str(_field(raw, "document_id", required=True)),
        document_version=str(_field(raw, "document_version", "v1")),
        text=str(_field(raw, "text", required=True)),
        page_number=_parse_optional_page_number(_field(raw, "page_number", None)),
        parent_id=_field(raw, "parent_id", None),
        section_path=tuple(section_raw) if section_raw is not None else (),
        tenant_id=str(_field(raw, "tenant_id", "")),
        access_control=frozenset(acl_raw) if acl_raw is not None else frozenset(),
        metadata=dict(meta_raw) if meta_raw is not None else {},
        provenance=dict(prov_raw) if prov_raw is not None else {"source_type": "unknown"},
        block_id=block_id,
        location=_parse_optional_location(_field(raw, "location", None)),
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
