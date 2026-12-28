"""Startup readiness of the facade's database (docs/component_b.md section 29).

`check` answers with reasons; an empty list means ready. A passed check is remembered for the
connection settings it was made with, so searches pay for it once per process. A failed one is
never remembered: the next call checks again.

Reasons name extensions, migrations, roles and relations only, never data or connection details.
"""

from component_b.store.embedding_config import load_active
from component_b.store.migrate import migration_files

FACADE_ROLE = "b_facade"
REQUIRED_EXTENSIONS = ("vector", "pg_search")
# everything migrations 005-010 give the facade role, and nothing else
EXPECTED_GRANTS = frozenset(
    {
        ("chunks", "SELECT"),
        ("parent_chunks", "SELECT"),
        ("chunk_origins", "SELECT"),
        ("index_config", "SELECT"),
        ("document_state_counts", "SELECT"),
        ("schema_migrations", "SELECT"),
        ("search_audit", "INSERT"),
        ("search_audit_audit_id_seq", "USAGE"),
    }
)

# relations of the public schema that do not belong to an extension
_GRANTS_SQL = """
SELECT c.relname, p.priv
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
CROSS JOIN LATERAL unnest(
    CASE WHEN c.relkind = 'S' THEN ARRAY['USAGE', 'SELECT', 'UPDATE']
    ELSE ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']
    END) AS p(priv)
WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
  AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_class'::regclass
                  AND d.objid = c.oid AND d.deptype = 'e')
  AND CASE
      WHEN c.relkind = 'S' THEN has_sequence_privilege(%s::name, c.oid, p.priv)
      WHEN p.priv IN ('SELECT', 'INSERT', 'UPDATE', 'REFERENCES')
          THEN has_any_column_privilege(%s::name, c.oid, p.priv)
      ELSE has_table_privilege(%s::name, c.oid, p.priv)
  END
"""

_passed: str | None = None


def passed(settings: str) -> bool:
    return _passed == settings


def remember(settings: str | None) -> None:
    """The settings the check passed with; None forgets."""
    global _passed
    _passed = settings


def check(conn) -> list[str]:
    """Why the database behind `conn` is not ready. `conn` needs only `execute`, and must not
    require the vector type to be registered (it may be what is missing)."""
    installed = {r[0] for r in conn.execute("SELECT extname FROM pg_extension").fetchall()}
    missing = [e for e in REQUIRED_EXTENSIONS if e not in installed]
    if missing:
        return [f"missing extension: {', '.join(missing)}"]
    reasons = _check_migrations(conn)
    if reasons:  # the later checks read what the migrations create
        return reasons
    return _check_embedding(conn) + _check_grants(conn)


def _check_migrations(conn) -> list[str]:
    readable = conn.execute(
        "SELECT to_regclass('public.schema_migrations') IS NOT NULL AND "
        "has_table_privilege(to_regclass('public.schema_migrations'), 'SELECT')"
    ).fetchone()[0]
    if not readable:
        return ["schema_migrations is missing or not readable: run the migrations"]
    done = {r[0] for r in conn.execute("SELECT name FROM schema_migrations").fetchall()}
    missing = [p.name for p in migration_files() if p.name not in done]
    return [f"migrations not applied: {', '.join(missing)}"] if missing else []


def _check_embedding(conn) -> list[str]:
    """The configured embedding is usable: a valid setting, a vector column of its dimension,
    and (once anything is indexed) searchable chunks that carry its version."""
    try:
        active = load_active(conn, refresh=True)
    except (ValueError, KeyError, TypeError, AttributeError):
        return ["index_config.active_embedding is not a valid embedding"]
    column = conn.execute(
        "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
        "WHERE attrelid = 'public.chunks'::regclass AND attname = %s AND NOT attisdropped",
        (active.column,),
    ).fetchone()
    if column is None or column[0] != f"vector({active.dim})":
        return [f"chunks.{active.column} is not a vector({active.dim}) column"]
    orphaned = conn.execute(
        "SELECT EXISTS (SELECT 1 FROM chunks WHERE status = 'ACTIVE') AND NOT EXISTS "
        f"(SELECT 1 FROM chunks WHERE status = 'ACTIVE' AND {active.version_column} = %s)",
        (active.version,),
    ).fetchone()[0]
    return [f"no searchable chunk has the active embedding {active.version}"] if orphaned else []


def _check_grants(conn) -> list[str]:
    """b_facade has exactly the expected grants; a login role made from it has no more."""
    attributes = conn.execute(
        "SELECT rolsuper OR rolcreaterole OR rolcreatedb OR rolbypassrls FROM pg_roles "
        "WHERE rolname = %s",
        (FACADE_ROLE,),
    ).fetchone()
    if attributes is None:
        return [f"role {FACADE_ROLE} does not exist"]
    reasons = [f"role {FACADE_ROLE} has administrative attributes"] if attributes[0] else []
    roles = [FACADE_ROLE]
    login = conn.execute(
        "SELECT current_user FROM pg_roles WHERE rolname = current_user AND NOT rolsuper "
        "AND rolname <> %s AND pg_has_role(current_user, %s, 'MEMBER')",
        (FACADE_ROLE, FACADE_ROLE),
    ).fetchone()
    if login:
        roles.append(login[0])
    for role in roles:
        rows = conn.execute(_GRANTS_SQL, (role, role, role)).fetchall()
        held = {(r[0], r[1]) for r in rows}
        if conn.execute(
            "SELECT has_schema_privilege(%s::name, 'public', 'CREATE')", (role,)
        ).fetchone()[0]:
            held.add(("schema public", "CREATE"))
        extra = sorted(held - EXPECTED_GRANTS)
        if extra:
            reasons.append(f"role {role} has unexpected grants: {_names(extra)}")
        absent = sorted(EXPECTED_GRANTS - held)
        if role == FACADE_ROLE and absent:
            reasons.append(f"role {role} is missing grants: {_names(absent)}")
    return reasons


def _names(grants: list[tuple[str, str]]) -> str:
    return ", ".join(f"{privilege} on {relation}" for relation, privilege in grants)
