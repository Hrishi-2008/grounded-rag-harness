"""Connections. DSN comes from B_DATABASE_URL (default: the docker-compose database)."""

import os

import psycopg
from pgvector.psycopg import register_vector

DEFAULT_DSN = "postgresql://postgres:postgres@localhost:5433/component_b"


def default_dsn() -> str:
    return os.environ.get("B_DATABASE_URL", DEFAULT_DSN)


def connect(dsn: str | None = None, *, autocommit: bool = False) -> psycopg.Connection:
    """Open a connection with the pgvector adapter registered (needs the extension installed)."""
    conn = psycopg.connect(dsn or default_dsn(), autocommit=autocommit)
    register_vector(conn)
    return conn
