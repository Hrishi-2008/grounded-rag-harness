"""Facade connections: read-only by construction.

The facade needs only SELECT on `chunks` and `parent_chunks` (role `b_facade`, migration 005).
Sessions are also opened with default_transaction_read_only=on, so even a bug or a more
privileged DSN cannot write through the facade.
"""

import os
import threading

import psycopg
from pgvector.psycopg import register_vector

from component_b.store.db import default_dsn

from . import readiness

_lock = threading.Lock()
_config: dict = {"dsn": None, "options": ""}
_iterative_scan: bool | None = None


def configure(dsn: str | None = None, *, options: str = "") -> None:
    """Set the facade's DSN (default: B_FACADE_DATABASE_URL, else B_DATABASE_URL) and optional
    libpq `options` (deployment tuning, e.g. planner settings). Not reachable from a search
    request."""
    global _iterative_scan
    from .active import reset_cache

    reset_cache()
    readiness.remember(None)
    with _lock:
        _config.update(dsn=dsn, options=options)
        _iterative_scan = None


def facade_dsn() -> str:
    return _config["dsn"] or os.environ.get("B_FACADE_DATABASE_URL") or default_dsn()


def settings() -> str:
    """What a passed readiness check is remembered for."""
    return f"{facade_dsn()} {_config['options']}"


def connect(connect_timeout: int = 10, *, vector: bool = True) -> psycopg.Connection:
    options = "-c default_transaction_read_only=on " + _config["options"]
    conn = psycopg.connect(facade_dsn(), options=options.strip(), connect_timeout=connect_timeout)
    if vector:  # the readiness check connects without: the extension may be what is missing
        register_vector(conn)
    return conn


def connect_audit() -> psycopg.Connection:
    """Writable autocommit connection used only to append to `search_audit` (b_facade has
    INSERT on that table and nothing else)."""
    return psycopg.connect(facade_dsn(), autocommit=True, connect_timeout=5)


def supports_iterative_scan(conn: psycopg.Connection) -> bool:
    """pgvector >= 0.8.0 has hnsw.iterative_scan."""
    global _iterative_scan
    if _iterative_scan is None:
        row = conn.execute(
            "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
        ).fetchone()
        try:
            major, minor = (int(x) for x in row[0].split(".")[:2])
            _iterative_scan = (major, minor) >= (0, 8)
        except (TypeError, ValueError, AttributeError):
            _iterative_scan = False
    return _iterative_scan
