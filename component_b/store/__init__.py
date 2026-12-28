"""M4: Postgres store (pgvector + ParadeDB BM25)."""

from .cache import PostgresEmbeddingCache
from .db import connect, default_dsn
from .ingest import DeliveryIngestResult, IngestResult, ingest, ingest_delivery
from .migrate import migrate
from .writer import WriteResult, write_staging

__all__ = [
    "DeliveryIngestResult",
    "IngestResult",
    "PostgresEmbeddingCache",
    "WriteResult",
    "connect",
    "default_dsn",
    "ingest",
    "ingest_delivery",
    "migrate",
    "write_staging",
]
