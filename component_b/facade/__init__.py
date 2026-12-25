"""M6: the only read path into Component B."""

from .db import configure
from .search import (
    active_embedding_version,
    embed_query,
    get_chunks,
    get_neighbors,
    get_parent,
    health,
    keyword_search,
    vector_search,
)

__all__ = [
    "active_embedding_version",
    "configure",
    "embed_query",
    "get_chunks",
    "get_neighbors",
    "get_parent",
    "health",
    "keyword_search",
    "vector_search",
]
