"""M3 Embedding Batcher & Cache (docs/component_b.md section 4, M3).

embed_chunks: cache first, embed only the misses (sorted by length, in batches), L2-normalise,
write back to the cache. embed_query: the one function Component C calls for query vectors.
"""

import hashlib
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from component_b.contracts import ChildChunk, DocumentState, EmbeddedChunk, ErrorCode
from component_b.errors import raise_b

from .cache import EmbeddingCache, InMemoryEmbeddingCache
from .config import (
    DEFAULT_CONFIG,
    DIMENSION,
    EMBEDDING_VERSION,
    PASSAGE_PREFIX,
    QUERY_PREFIX,
    EmbedderConfig,
)
from .model import EmbeddingModel, get_model

STAGE = "M3_embedder"

DEFAULT_CACHE = InMemoryEmbeddingCache()


@dataclass
class EmbedStats:
    """Filled in by embed_chunks when passed in."""

    chunks: int = 0
    unique_texts: int = 0
    cache_hits: int = 0
    cache_misses: int = 0
    model_calls: int = 0  # batches sent to the model

    @property
    def hit_rate(self) -> float:
        return self.cache_hits / self.unique_texts if self.unique_texts else 0.0


def cache_key(embed_text: str, version: str | None = None) -> str:
    return hashlib.sha256(((version or EMBEDDING_VERSION) + embed_text).encode("utf-8")).hexdigest()


def l2_normalize(vectors: np.ndarray) -> np.ndarray:
    v = np.asarray(vectors, dtype=np.float64)
    norms = np.linalg.norm(v, axis=1, keepdims=True)
    if not np.all(np.isfinite(v)) or np.any(norms == 0):
        raise ValueError("model returned a zero or non-finite vector")
    return v / norms


def _encode_with_retry(
    model: EmbeddingModel,
    texts: list[str],
    config: EmbedderConfig,
    sleep: Callable[[float], None],
    ids: dict,
    dimension: int = DIMENSION,
) -> np.ndarray:
    last: Exception | None = None
    for attempt in range(1, config.max_attempts + 1):
        try:
            out = l2_normalize(model.encode(texts))
            if out.shape != (len(texts), dimension):
                raise ValueError(f"expected shape {(len(texts), dimension)}, got {out.shape}")
            return out
        except Exception as err:  # model, runtime or shape errors all count as a failed attempt
            last = err
            if attempt < config.max_attempts:
                sleep(config.backoff_seconds * 2 ** (attempt - 1))
    raise_b(
        ErrorCode.B_EMBED_FAILED,
        f"Embedding failed after {config.max_attempts} attempts ({type(last).__name__}).",
        stage=STAGE,
        retryable=True,
        resulting_state=DocumentState.EMBED_FAILED if ids else None,
        **ids,
    )


def embed_chunks(
    children: Sequence[ChildChunk],
    *,
    model: EmbeddingModel | None = None,
    cache: EmbeddingCache | None = None,
    config: EmbedderConfig = DEFAULT_CONFIG,
    version: str | None = None,
    stats: EmbedStats | None = None,
    sleep: Callable[[float], None] = time.sleep,
    dimension: int = DIMENSION,
) -> list[EmbeddedChunk]:
    version = version or EMBEDDING_VERSION
    cache = DEFAULT_CACHE if cache is None else cache
    stats = stats if stats is not None else EmbedStats()
    ids = (
        {"document_id": children[0].document_id, "document_version": children[0].document_version}
        if children
        else {}
    )

    keys = [cache_key(c.embed_text, version) for c in children]
    unique: dict[str, str] = {}  # key -> embed_text, first occurrence wins
    for c, k in zip(children, keys, strict=True):
        unique.setdefault(k, c.embed_text)
    cached = cache.get_many(list(unique))
    misses = [k for k in unique if k not in cached]
    stats.chunks += len(children)
    stats.unique_texts += len(unique)
    stats.cache_hits += len(unique) - len(misses)
    stats.cache_misses += len(misses)

    if misses:
        model = model or get_model()
        misses.sort(key=lambda k: (len(unique[k]), k))  # similar lengths: less padding
        fresh: dict[str, list[float]] = {}
        for i in range(0, len(misses), config.batch_size):
            batch = misses[i : i + config.batch_size]
            stats.model_calls += 1
            vectors = _encode_with_retry(
                model, [PASSAGE_PREFIX + unique[k] for k in batch], config, sleep, ids, dimension
            )
            fresh.update({k: v.tolist() for k, v in zip(batch, vectors, strict=True)})
        cache.put_many(fresh)
        cached.update(fresh)

    return [
        EmbeddedChunk(**c.model_dump(), vector=cached[k], embedding_version=version)
        for c, k in zip(children, keys, strict=True)
    ]


def embed_query(
    text: str,
    *,
    model: EmbeddingModel | None = None,
    config: EmbedderConfig = DEFAULT_CONFIG,
    sleep: Callable[[float], None] = time.sleep,
    dimension: int = DIMENSION,
) -> list[float]:
    """Query vector: same model, the model card's query instruction, L2-normalised.
    `dimension` is only changed when another model is evaluated (re-embedding)."""
    model = model or get_model()
    return _encode_with_retry(model, [QUERY_PREFIX + text], config, sleep, {}, dimension)[
        0
    ].tolist()
