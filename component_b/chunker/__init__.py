"""M2: structure-aware chunker."""

from .chunker import chunk, chunk_id_for, parent_id_for, text_hash
from .config import CHUNKER_VERSION

__all__ = ["CHUNKER_VERSION", "chunk", "chunk_id_for", "parent_id_for", "text_hash"]
