"""M6: the only read path into Component B."""

from .active import ActiveEmbedding
from .db import configure
from .search import (
    active_embedding_version,
    embed_query,
    get_chunks,
    get_neighbors,
    get_origins,
    get_parent,
    health,
    keyword_search,
    lookup_by_revision,
    vector_search,
)

__all__ = [
    "ActiveEmbedding",
    "active_embedding_version",
    "configure",
    "embed_query",
    "get_chunks",
    "get_neighbors",
    "get_origins",
    "get_parent",
    "health",
    "keyword_search",
    "lookup_by_revision",
    "vector_search",
]
