"""Search API contract (docs/component_b.md section 7).

Permission filters are not part of `SearchFilters`: filters can only narrow results, and
unknown keys (e.g. `access_control`) are rejected by `extra="forbid"`.
"""

from datetime import date
from typing import Literal

from pydantic import Field

from .chunks import ChunkRecord
from .document import Strict
from .enums import SearchType, TrustLevel
from .errors import BError


class SearchContext(Strict):
    """Built from the gateway's verified token. Never from the user's message."""

    tenant_id: str = Field(min_length=1)
    principals: list[str] = Field(min_length=1)
    request_id: str = Field(min_length=1)
    deadline_ms: int = Field(gt=0)


class SearchFilters(Strict):
    doc_type: list[str] | None = None
    trust_level: list[TrustLevel] | None = None
    effective_on: date | None = None
    include_superseded: bool = False


class SearchRequest(Strict):
    context: SearchContext
    query_text: str | None = None
    query_vector: list[float] | None = None
    k: int = Field(default=30, ge=1, le=200)
    filters: SearchFilters = Field(default_factory=SearchFilters)


class SearchResult(Strict):
    rank: int = Field(ge=1)
    score: float
    chunk: ChunkRecord


class SearchResponse(Strict):
    request_id: str
    search_type: SearchType
    index_version: str
    results: list[SearchResult]
    returned: int = Field(ge=0)
    filtered_out_by_acl: None = Field(
        default=None, description="Always null to the caller: a count would leak existence."
    )
    took_ms: int = Field(ge=0)
    status: Literal["ok", "error"]
    error: BError | None = None


class HealthStatus(Strict):
    """Operational view from `facade.health()`. Aggregate only; contains no document content."""

    status: Literal["ok", "degraded", "down"]
    embedding_version: str
    counts_by_status: dict[str, int]
    documents_by_state: dict[str, int] = Field(
        default_factory=dict,
        description="Document versions per state, including QUARANTINED, EMBED_FAILED and "
        "INDEX_FAILED. Failed documents are never searchable; list_failed() names them.",
    )
    stale_embedding_chunks: int = Field(
        ge=0, description="Chunks whose embedding_version is not the active one (never searched)."
    )
    indexes: dict[str, Literal["valid", "invalid", "missing"]]
    problems: list[str] = Field(default_factory=list)
