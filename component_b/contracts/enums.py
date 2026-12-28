"""Enumerations shared by all Component B contracts."""

from enum import StrEnum


class TrustLevel(StrEnum):
    APPROVED = "approved"
    DRAFT = "draft"
    EXTERNAL = "external"
    ARCHIVED = "archived"


class DocumentState(StrEnum):
    RECEIVED = "RECEIVED"
    ENRICHED = "ENRICHED"
    CHUNKED = "CHUNKED"
    EMBEDDED = "EMBEDDED"
    STAGING = "STAGING"
    ACTIVE = "ACTIVE"
    SUPERSEDED = "SUPERSEDED"
    DELETED = "DELETED"
    QUARANTINED = "QUARANTINED"
    EMBED_FAILED = "EMBED_FAILED"
    INDEX_FAILED = "INDEX_FAILED"


FAILED_STATES = frozenset(
    {DocumentState.QUARANTINED, DocumentState.EMBED_FAILED, DocumentState.INDEX_FAILED}
)  # persisted with an error; never searchable; a re-ingest replaces them


class ChunkType(StrEnum):
    TEXT = "text"
    TABLE = "table"
    LIST = "list"


class SearchType(StrEnum):
    VECTOR = "vector"
    KEYWORD = "keyword"


class ErrorCode(StrEnum):
    # Ingestion (offline)
    B_INPUT_INVALID = "B_INPUT_INVALID"
    B_UPSTREAM_INCOMPLETE = "B_UPSTREAM_INCOMPLETE"
    B_SECURITY_NOT_PASSED = "B_SECURITY_NOT_PASSED"
    B_ACL_MISSING = "B_ACL_MISSING"
    B_METADATA_INVALID = "B_METADATA_INVALID"
    B_CHUNK_INVARIANT = "B_CHUNK_INVARIANT"
    B_SOURCE_MAP_AMBIGUOUS = "B_SOURCE_MAP_AMBIGUOUS"
    B_EMBED_FAILED = "B_EMBED_FAILED"
    B_INDEX_WRITE_FAILED = "B_INDEX_WRITE_FAILED"
    B_VERSION_CONFLICT = "B_VERSION_CONFLICT"  # no longer raised by ingest: see B_STALE_GENERATION
    B_STALE_GENERATION = "B_STALE_GENERATION"
    B_INVALID_TRANSITION = "B_INVALID_TRANSITION"
    B_DUPLICATE_VERSION = "B_DUPLICATE_VERSION"
    # Search (online)
    B_CONTEXT_REQUIRED = "B_CONTEXT_REQUIRED"
    B_INVALID_REQUEST = "B_INVALID_REQUEST"
    B_TIMEOUT = "B_TIMEOUT"
    B_BACKEND_UNAVAILABLE = "B_BACKEND_UNAVAILABLE"
    B_EMBEDDING_VERSION_MISMATCH = "B_EMBEDDING_VERSION_MISMATCH"
