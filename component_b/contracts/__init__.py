"""Pydantic v2 contracts for Component B."""

from .chunks import ChildChunk, ChunkMetadata, ChunkRecord, EmbeddedChunk, ParentChunk
from .document import (
    BInputDocument,
    EnrichedDocument,
    IngestionManifest,
    InputBlock,
    InputPage,
    InputSection,
    InputTable,
    Locator,
)
from .enums import (
    ChunkType,
    DocumentState,
    ErrorCode,
    SearchType,
    TrustLevel,
)
from .errors import BError
from .search import (
    HealthStatus,
    SearchContext,
    SearchFilters,
    SearchRequest,
    SearchResponse,
    SearchResult,
)

# Models exported as JSON Schemas to contracts/schemas/ (see scripts/export_schemas.py).
EXPORTED_MODELS = [
    BInputDocument,
    IngestionManifest,
    EnrichedDocument,
    ParentChunk,
    ChildChunk,
    EmbeddedChunk,
    ChunkRecord,
    SearchContext,
    SearchRequest,
    SearchResponse,
    HealthStatus,
    BError,
]

__all__ = [
    "EXPORTED_MODELS",
    "BError",
    "BInputDocument",
    "ChildChunk",
    "ChunkMetadata",
    "ChunkRecord",
    "ChunkType",
    "DocumentState",
    "EmbeddedChunk",
    "EnrichedDocument",
    "ErrorCode",
    "IngestionManifest",
    "InputBlock",
    "InputPage",
    "InputSection",
    "InputTable",
    "Locator",
    "ParentChunk",
    "HealthStatus",
    "SearchContext",
    "SearchFilters",
    "SearchRequest",
    "SearchResponse",
    "SearchResult",
    "SearchType",
    "TrustLevel",
]
