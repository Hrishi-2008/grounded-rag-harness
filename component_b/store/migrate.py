"""Plain-SQL migrations: run `migrations/*.sql` in filename order, once each.

python -m component_b.store.migrate [dsn]
"""

import sys
from pathlib import Path

import psycopg

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_LOCK_KEY = 7_262_001  # serialises concurrent migrators


def migration_files(directory: Path = MIGRATIONS_DIR) -> list[Path]:
    return sorted(directory.glob("*.sql"))


def migrate(dsn: str | None = None, directory: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply pending migrations; return the names applied this time."""
    from .db import default_dsn

    applied_now: list[str] = []
    with psycopg.connect(dsn or default_dsn(), autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (_LOCK_KEY,))
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
            )
            done = {r[0] for r in conn.execute("SELECT name FROM schema_migrations")}
            for path in migration_files(directory):
                if path.name in done:
                    continue
                with conn.transaction():
                    conn.execute(path.read_text(encoding="utf-8"))
                    conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
                applied_now.append(path.name)
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (_LOCK_KEY,))
    return applied_now


if __name__ == "__main__":
    for name in migrate(sys.argv[1] if len(sys.argv) > 1 else None) or ["(nothing to apply)"]:
        print(name)
