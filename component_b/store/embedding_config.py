"""Which embeddings are served and written (docs 9.5 "flip active_embedding_version").

Default: the embedder's EMBEDDING_VERSION in `chunks.embedding`. After `scripts/reembed.py
--apply`, `index_config['active_embedding']` points at the next model, stored in
`chunks.embedding_next`. While a backfill runs, `index_config['pending_embedding']` names the
next model so ingestion writes its vector too. The active row is cached for a few seconds per
process (search); ingestion and lifecycle read it fresh.
"""

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

import psycopg

from component_b.embedder import DIMENSION, MODEL_NAME, MODEL_REVISION
from component_b.embedder import embedder as _embedder

TTL_SECONDS = 5.0
COLUMN_CURRENT = "embedding"
COLUMN_NEXT = "embedding_next"
INDEX_NAMES = {
    COLUMN_CURRENT: "chunks_embedding_hnsw",
    COLUMN_NEXT: "chunks_embedding_next_hnsw",
}


@dataclass(frozen=True)
class ActiveEmbedding:
    version: str
    model: str
    revision: str
    dim: int
    column: str  # "embedding" or "embedding_next": a closed set, safe to put in SQL

    @property
    def version_column(self) -> str:
        return "embedding_version" if self.column == COLUMN_CURRENT else "embedding_next_version"

    @property
    def index_name(self) -> str:
        return INDEX_NAMES[self.column]


_lock = threading.Lock()
_cache: tuple[float, dict | None] | None = None


def default_active() -> ActiveEmbedding:
    return ActiveEmbedding(
        _embedder.EMBEDDING_VERSION, MODEL_NAME, MODEL_REVISION, DIMENSION, COLUMN_CURRENT
    )


def reset_cache() -> None:
    global _cache
    with _lock:
        _cache = None


_override: ContextVar[ActiveEmbedding | None] = ContextVar(
    "active_embedding_override", default=None
)


@contextmanager
def serving(active: ActiveEmbedding) -> Iterator[None]:
    """Admin/eval hook (not a request parameter): inside the block this thread searches the
    given embedding instead of the configured one, e.g. to evaluate the next model before
    `--apply`. Permission filters are unchanged."""
    token = _override.set(active)
    try:
        yield
    finally:
        _override.reset(token)


def load_active(
    conn: psycopg.Connection, *, fresh: bool = False, refresh: bool = False
) -> ActiveEmbedding:
    """The active embedding. `fresh=True` bypasses the per-process cache and the `serving`
    override (ingestion and lifecycle use it: they must write and check what is really active).
    `refresh=True` reads the database and updates the cache but keeps the override (a search
    that compares versions)."""
    global _cache
    forced = None if fresh else _override.get()
    if forced is not None:
        return forced
    with _lock:
        fresh_enough = (
            not (fresh or refresh) and _cache is not None and _cache[0] > time.monotonic()
        )
        row = _cache[1] if fresh_enough else None
    if not fresh_enough:
        found = conn.execute(
            "SELECT value FROM index_config WHERE key = 'active_embedding'"
        ).fetchone()
        row = found[0] if found else None
        if not fresh:
            with _lock:
                _cache = (time.monotonic() + TTL_SECONDS, row)
    return _spec(row, "active_embedding") if row else default_active()


def _spec(row: dict, key: str) -> ActiveEmbedding:
    column = row.get("column", COLUMN_NEXT)
    if column not in INDEX_NAMES:  # never let config put anything else into SQL
        raise ValueError(f"index_config.{key} has an unknown column {column!r}")
    return ActiveEmbedding(row["version"], row["model"], row["revision"], int(row["dim"]), column)


def load_pending(conn: psycopg.Connection) -> ActiveEmbedding | None:
    """The embedding being backfilled right now (set by scripts/reembed.py), or None."""
    found = conn.execute(
        "SELECT value FROM index_config WHERE key = 'pending_embedding'"
    ).fetchone()
    return _spec(found[0], "pending_embedding") if found and found[0] else None


def write_targets(conn: psycopg.Connection) -> list[ActiveEmbedding]:
    """Every embedding a newly ingested chunk must get a vector for: the ACTIVE one, plus the
    PENDING one while a backfill runs. Distinct columns, active first."""
    targets = [load_active(conn, fresh=True)]
    pending = load_pending(conn)
    if pending is not None and pending.column not in {t.column for t in targets}:
        targets.append(pending)
    return targets
