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
from .origin import ChunkOrigin

SEARCH_SCHEMA_VERSION = "component-b.search.v1"
LOOKUP_SCHEMA_VERSION = "component-b.lookup.v1"
# A principal is already canonical; the facade never adds or guesses a prefix.
PRINCIPAL_PATTERN = r"^(group|user|role):\S(.*\S)?$"
MAX_LOOKUP_ITEMS = 50
MAX_LOOKUP_CHUNKS = 1000
BM25_INDEX_VERSION = "bm25-v1"  # the BM25 index definition of migration 003


class QueryEmbedding(Strict):
    """A query vector and the version of the model that made it (embed_query_versioned)."""

    vector: list[float]
    embedding_version: str


class SearchContext(Strict):
    """Built from the gateway's verified token. Never from the user's message."""

    tenant_id: str = Field(min_length=1, description="Only this tenant's chunks are visible.")
    principals: list[str] = Field(
        min_length=1,
        description="Canonical principals of the caller, e.g. 'group:hr'. The facade rejects "
        "any other form with B_INVALID_REQUEST.",
        json_schema_extra={"items": {"type": "string", "pattern": PRINCIPAL_PATTERN}},
    )
    request_id: str = Field(min_length=1, description="Echoed in responses and errors.")
    deadline_ms: int = Field(
        gt=0, strict=True, description="Time left for this call, in milliseconds."
    )
    trace_id: str | None = Field(default=None, description="Caller's trace id, for logs.")


class SearchFilters(Strict):
    doc_type: list[str] | None = None
    trust_level: list[TrustLevel] | None = None
    effective_on: date | None = None
    include_superseded: bool = False


class SearchRequest(Strict):
    context: SearchContext
    query_text: str | None = None
    query_vector: list[float] | None = None
    embedding_version: str | None = Field(
        default=None, description="Version query_vector was made with (vector_search)."
    )
    k: int = Field(default=30, ge=1, le=200)
    filters: SearchFilters = Field(default_factory=SearchFilters)


class SearchResult(Strict):
    rank: int = Field(ge=1)
    score: float
    chunk: ChunkRecord


class SearchResponse(Strict):
    schema_version: Literal["component-b.search.v1"] = SEARCH_SCHEMA_VERSION
    request_id: str
    search_type: SearchType
    index_version: str = Field(
        description="'<embedding_version>|bm25-v1|gen:<digest>': what served this answer. gen is a "
        "digest of the generation_ids in the results, 'none' when there are none."
    )
    embedding_version: str = Field(description="The embedding version that served this answer.")
    results: list[SearchResult]
    returned: int = Field(ge=0)
    filtered_out_by_acl: None = Field(
        default=None, description="Always null to the caller: a count would leak existence."
    )
    took_ms: int = Field(ge=0)
    status: Literal["ok", "error"]
    error: BError | None = None


class ChunkIdsRequest(Strict):
    """get_chunks / get_origins."""

    context: SearchContext
    chunk_ids: list[str] = Field(max_length=200)
    include_superseded: bool = False


class ChunkRequest(Strict):
    """get_parent (chunk_id only) / get_neighbors."""

    context: SearchContext
    chunk_id: str = Field(min_length=1)
    before: int = Field(default=1, ge=0, le=20)
    after: int = Field(default=1, ge=0, le=20)
    include_superseded: bool = False


class RevisionRef(Strict):
    """One revision the platform registry asks for. chunk_ids null means all its chunks."""

    document_id: str = Field(min_length=1)
    document_version: str = Field(min_length=1)
    generation_id: str = Field(min_length=1)
    chunk_ids: list[str] | None = Field(default=None, min_length=1, max_length=200)


class LookupRequest(Strict):
    context: SearchContext
    items: list[RevisionRef] = Field(min_length=1, max_length=MAX_LOOKUP_ITEMS)
    include_superseded: bool = False


class LookupChunk(Strict):
    chunk: ChunkRecord
    origin: ChunkOrigin


class LookupItem(Strict):
    document_id: str
    document_version: str
    generation_id: str
    chunks: list[LookupChunk] = Field(min_length=1)


class RevisionLookupResponse(Strict):
    """Only what the caller may read. A requested item that is unknown, forbidden, replaced or
    deleted is simply absent; nothing says which, and nothing is counted."""

    schema_version: Literal["component-b.lookup.v1"] = LOOKUP_SCHEMA_VERSION
    request_id: str
    index_version: str = Field(description="Same form as SearchResponse.index_version.")
    embedding_version: str
    items: list[LookupItem]
    took_ms: int = Field(ge=0)


class Readiness(Strict):
    """facade.check_ready(): ready only when there is no reason not to be."""

    ready: bool
    reasons: list[str] = Field(default_factory=list)


class HealthStatus(Strict):
    """Operational view from `facade.health()`. Aggregate only; contains no document content."""

    status: Literal["ok", "degraded", "not_ready", "down"]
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
