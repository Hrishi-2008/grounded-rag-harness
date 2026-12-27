"""M2: structure-aware chunking and source maps."""

from .chunker import (
    chunk,
    chunk_id_for,
    chunk_sources,
    chunk_with_origins,
    parent_id_for,
    text_hash,
)
from .config import CHUNKER_VERSION
from .origin import build_origins, exact_digest

__all__ = [
    "CHUNKER_VERSION",
    "build_origins",
    "chunk",
    "chunk_id_for",
    "chunk_sources",
    "chunk_with_origins",
    "exact_digest",
    "parent_id_for",
    "text_hash",
]
