"""Re-export: the active-embedding logic lives in `component_b.store.embedding_config` so that
ingestion and lifecycle can use it without importing the facade."""

from component_b.store.embedding_config import (  # noqa: F401
    COLUMN_CURRENT,
    COLUMN_NEXT,
    INDEX_NAMES,
    TTL_SECONDS,
    ActiveEmbedding,
    default_active,
    load_active,
    load_pending,
    reset_cache,
    serving,
    write_targets,
)
