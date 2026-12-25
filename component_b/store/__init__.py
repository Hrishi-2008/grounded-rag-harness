"""M4: Postgres store (pgvector + ParadeDB BM25)."""

from .cache import PostgresEmbeddingCache
from .db import connect, default_dsn
from .ingest import IngestResult, ingest
from .migrate import migrate
from .writer import WriteResult, write_staging

__all__ = [
    "IngestResult",
    "PostgresEmbeddingCache",
    "WriteResult",
    "connect",
    "default_dsn",
    "ingest",
    "migrate",
    "write_staging",
]
