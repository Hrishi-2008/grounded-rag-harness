"""M3: embeddings (the only ML in Component B)."""

from .cache import EmbeddingCache, InMemoryEmbeddingCache
from .config import (
    DIMENSION,
    EMBEDDING_VERSION,
    MODEL_NAME,
    MODEL_REVISION,
    PREFIX_SCHEME,
    EmbedderConfig,
)
from .embedder import EmbedStats, cache_key, embed_chunks, embed_query
from .model import EmbeddingModel, get_model

__all__ = [
    "DIMENSION",
    "EMBEDDING_VERSION",
    "MODEL_NAME",
    "MODEL_REVISION",
    "PREFIX_SCHEME",
    "EmbedStats",
    "EmbedderConfig",
    "EmbeddingCache",
    "EmbeddingModel",
    "InMemoryEmbeddingCache",
    "cache_key",
    "embed_chunks",
    "embed_query",
    "get_model",
]
