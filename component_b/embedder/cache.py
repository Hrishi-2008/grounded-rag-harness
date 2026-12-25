"""Embedding cache: cache_key = sha256(EMBEDDING_VERSION + embed_text) -> vector."""

from collections.abc import Mapping, Sequence
from typing import Protocol, runtime_checkable


@runtime_checkable
class EmbeddingCache(Protocol):
    def get_many(self, keys: Sequence[str]) -> dict[str, list[float]]:
        """Return the vectors that exist. Missing keys are simply absent from the result."""
        ...

    def put_many(self, items: Mapping[str, list[float]]) -> None: ...


class InMemoryEmbeddingCache:
    """Process-local cache. The Postgres-backed one (embedding_cache table) comes with the store."""

    def __init__(self) -> None:
        self._data: dict[str, list[float]] = {}

    def get_many(self, keys: Sequence[str]) -> dict[str, list[float]]:
        return {k: self._data[k] for k in keys if k in self._data}

    def put_many(self, items: Mapping[str, list[float]]) -> None:
        self._data.update({k: list(v) for k, v in items.items()})

    def __len__(self) -> int:
        return len(self._data)
