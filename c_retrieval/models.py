from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass(frozen=True)
class Identity:
    """Set by the platform. Never built from user-controlled input."""
    user_id: str
    tenant_id: str
    subjects: frozenset


@dataclass(frozen=True)
class Budget:
    deadline_ms: int = 1500
    max_chunks: int = 30


@dataclass(frozen=True)
class Refinement:
    attempt: int
    missing_information: tuple = ()
    seen_chunk_ids: frozenset = frozenset()


@dataclass(frozen=True)
class RetrievalRequest:
    request_id: str
    trace_id: str
    query: str
    identity: Optional[Identity]
    budget: Optional[Budget]
    refinement: Optional[Refinement] = None


@dataclass(frozen=True)
class AccessFilter:
    tenant_id: str
    subjects: frozenset
    request_id: str | None = field(default=None, compare=False)
    trace_id: str | None = field(default=None, compare=False)
    deadline_ms: int | None = field(default=None, compare=False)
    started_at: float | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class RankedChunk:
    chunk_id: str
    rank: int
    score: float
    document_id: Optional[str] = None
    document_version: Optional[str] = None
    generation_id: Optional[str] = None


@dataclass(frozen=True)
class Chunk:
    """ChunkRecord owned by Component B (derived from Component A's NormalizedDocument)."""
    chunk_id: str
    document_id: str
    document_version: str
    text: str
    page_number: Optional[int]
    parent_id: Optional[str]
    section_path: tuple
    tenant_id: str
    access_control: frozenset
    metadata: dict = field(default_factory=dict, compare=False, hash=False)
    provenance: dict = field(default_factory=dict, compare=False, hash=False)
    block_id: Optional[str] = None
    location: Optional[dict] = field(default=None, compare=False, hash=False)
    generation_id: Optional[str] = None
    representation_id: Optional[str] = None
    exact_digest: Optional[str] = None
    text_hash: Optional[str] = None
    page_start: Optional[int] = None
    page_end: Optional[int] = None
    char_start: Optional[int] = None
    char_end: Optional[int] = None
    source_block_ids: tuple = ()
    segments: tuple = ()


@dataclass(frozen=True)
class SubQuery:
    id: str
    text: str


@dataclass(frozen=True)
class QueryProfile:
    type: str                      # DIRECT | EXACT_TERM | MULTI_PART | COMPARISON
    parts: tuple = ()
    exact_terms: tuple = ()
    temporal_hint: bool = False
    needs_llm: bool = False


@dataclass(frozen=True)
class RetrievalPlan:
    strategy: str                  # KEYWORD | HYBRID
    sub_queries: tuple
    top_k_per_list: int
    final_top_k: int
    warnings: tuple = ()


@dataclass(frozen=True)
class ErrorInfo:
    code: str
    message: str
    retryable: bool


@dataclass
class ResultItem:
    """Single authorized candidate chunk returned to Component D.

    `page_number` is `int >= 1` for PDFs and `None` for non-paginated formats (DOCX, TXT, CSV, HTML),
    whose position is carried in `block_id` and `location` (from Component A v1.0).

    Note: `section_path`, `sub_query_ids`, `document_version`, `parent_id`, `block_id`, and `location`
    are PROPOSALS pending approval by Components B, D, E, and Role 6 (not final team contracts).
    """
    chunk_id: str
    document_id: str
    document_version: str
    text: str
    page_number: Optional[int]
    parent_id: Optional[str]
    section_path: list
    sub_query_ids: list
    vector_score: Optional[float]
    keyword_score: Optional[float]
    fused_rank: int
    provenance: dict
    metadata: dict
    block_id: Optional[str] = None
    location: Optional[dict] = None
    generation_id: Optional[str] = None
    representation_id: Optional[str] = None
    exact_digest: Optional[str] = None
    text_hash: Optional[str] = None
    page_start: Optional[int] = None
    page_end: Optional[int] = None
    char_start: Optional[int] = None
    char_end: Optional[int] = None
    source_block_ids: list = field(default_factory=list)
    segments: list = field(default_factory=list)


@dataclass
class RetrievalResultSet:
    """Output envelope returned by `retrieve()`.

    `retrieval_strategy` is emitted in lowercase ("hybrid" | "keyword") to match the Team Guide
    example, while internal `RetrievalPlan.strategy` constants remain uppercase ("HYBRID" | "KEYWORD").
    Extended fields (`original_query`, `status_reason`, `warnings`, `error`) are PROPOSALS pending
    approval by Components B, D, E, and Role 6 (not final team contracts).
    """
    query_id: str
    original_query: str
    retrieval_strategy: str        # "hybrid" | "keyword" (lowercase wire output)
    status: str                    # completed | empty | exhausted | error
    status_reason: Optional[str] = None
    warnings: list = field(default_factory=list)
    results: list = field(default_factory=list)
    error: Optional[ErrorInfo] = None
    trace_id: Optional[str] = None
    permission_scope_hash: Optional[str] = None
    schema_version: str = "component-c.retrieval.v1"
    attempt: int = 0

    def to_dict(self) -> dict:
        from dataclasses import asdict
        return asdict(self)
