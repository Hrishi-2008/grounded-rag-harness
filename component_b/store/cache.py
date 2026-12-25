"""Postgres-backed embedding cache (the `embedding_cache` table)."""

from collections.abc import Mapping, Sequence

import psycopg
from pgvector import Vector

from component_b.embedder import EMBEDDING_VERSION

from .db import connect


class PostgresEmbeddingCache:
    """Implements the `EmbeddingCache` protocol. Uses its own autocommit connection, so cached
    vectors survive when a document write is rolled back (and a retry skips the model)."""

    def __init__(self, dsn: str | None = None, *, version: str | None = None) -> None:
        self._dsn = dsn
        self._version = version or EMBEDDING_VERSION
        self._conn: psycopg.Connection | None = None

    def _connection(self) -> psycopg.Connection:
        if self._conn is None or self._conn.closed:
            self._conn = connect(self._dsn, autocommit=True)
        return self._conn

    def get_many(self, keys: Sequence[str]) -> dict[str, list[float]]:
        if not keys:
            return {}
        rows = self._connection().execute(
            "SELECT cache_key, embedding FROM embedding_cache "
            "WHERE cache_key = ANY(%s) AND embedding_version = %s",
            (list(keys), self._version),
        )
        return {key: [float(x) for x in vec.to_list()] for key, vec in rows}

    def put_many(self, items: Mapping[str, list[float]]) -> None:
        if not items:
            return
        with self._connection().cursor() as cur:
            cur.executemany(
                "INSERT INTO embedding_cache (cache_key, embedding_version, embedding) "
                "VALUES (%s, %s, %s) ON CONFLICT (cache_key) DO NOTHING",
                [(k, self._version, Vector(v)) for k, v in items.items()],
            )

    def close(self) -> None:
        if self._conn is not None and not self._conn.closed:
            self._conn.close()
