"""M5 Version / Re-Index Manager: activate, delete, purge, update_acl, reconcile.

Every state-changing function runs in ONE transaction and takes the per-(tenant, document)
advisory lock first, so it cannot race another upload, delete or ACL change of the same
document. Search filters on `status`/`is_latest`, so a commit is the moment a change becomes
visible, all at once.

Keys: a document is (tenant_id, document_id); a version is (tenant_id, document_id,
document_version); a generation adds generation_id (docs section 24). Admin functions take
`tenant_id` as a keyword. When it is left out it is looked up, and a document_id that exists in
more than one tenant is refused rather than guessed.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date

import psycopg

from component_b.contracts import DocumentState, ErrorCode
from component_b.errors import BException, raise_b
from component_b.generation import acl_digest
from component_b.store.embedding_config import load_active
from component_b.store.writer import advisory_key

from .failures import mark_staged_failed
from .states import check_transition

STAGE = "M5_lifecycle"
FLAG_OLDER_THAN_ACTIVE = "effective_date_older_than_active"

S = DocumentState

_GEN = "tenant_id = %s AND document_id = %s AND document_version = %s AND generation_id = %s"


def _lock(conn: psycopg.Connection, tenant_id: str, document_id: str) -> None:
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (advisory_key(tenant_id, document_id),))


def _missing(document_id: str, version: str | None) -> None:
    raise_b(
        ErrorCode.B_INPUT_INVALID,
        f"no such document: {document_id}" + (f" {version}" if version else ""),
        stage=STAGE,
        document_id=document_id,
        document_version=version,
    )


def resolve_tenant(conn: psycopg.Connection, document_id: str, tenant_id: str | None) -> str:
    """The tenant of an admin call. A given tenant_id is used as is; otherwise the document_id
    must exist in exactly one tenant."""
    if tenant_id:
        return tenant_id
    rows = conn.execute(
        "SELECT DISTINCT tenant_id FROM documents WHERE document_id = %s", (document_id,)
    ).fetchall()
    if not rows:
        _missing(document_id, None)
    if len(rows) > 1:
        raise_b(
            ErrorCode.B_INPUT_INVALID,
            f"{document_id} exists in several tenants: pass tenant_id",
            stage=STAGE,
            document_id=document_id,
        )
    return rows[0][0]


# --- activate -----------------------------------------------------------------------------


@dataclass(frozen=True)
class ActivationResult:
    document_id: str
    document_version: str
    state: DocumentState
    is_latest: bool
    superseded_version: str | None = None
    chunks: int = 0
    flags: list[str] = field(default_factory=list)
    generation_id: str | None = None
    previous_generation_id: str | None = None  # the generation this one replaced (same version)


def _target(
    conn: psycopg.Connection,
    tenant_id: str,
    document_id: str,
    version: str,
    generation_id: str | None,
) -> tuple[str, str] | None:
    """(generation_id, state) to activate: the given generation, else the STAGING one, else the
    live one (activating it is a no-op)."""
    row = conn.execute(
        "SELECT generation_id, state FROM documents WHERE tenant_id = %s AND document_id = %s "
        "AND document_version = %s AND (%s::text IS NULL OR generation_id = %s) "
        "ORDER BY CASE state WHEN 'STAGING' THEN 0 WHEN 'ACTIVE' THEN 1 WHEN 'SUPERSEDED' THEN 2 "
        "ELSE 3 END, created_at DESC LIMIT 1",
        (tenant_id, document_id, version, generation_id, generation_id),
    ).fetchone()
    return None if row is None else (row[0], row[1])


def discard_stale_staging(
    conn: psycopg.Connection,
    tenant_id: str,
    document_id: str,
    document_version: str,
    intended_acl_digest: str,
) -> int:
    """Delete STAGING generations of this version whose acl_digest is not the ACL we intend now.
    A crash after staging leaves a STAGING row with the permissions of that moment; activating it
    later would serve old permissions. Returns how many were discarded."""
    with conn.transaction():
        _lock(conn, tenant_id, document_id)
        rows = conn.execute(
            "DELETE FROM documents WHERE tenant_id = %s AND document_id = %s "
            "AND document_version = %s AND state = 'STAGING' "
            "AND acl_digest IS DISTINCT FROM %s RETURNING 1",
            (tenant_id, document_id, document_version, intended_acl_digest),
        ).fetchall()
    return len(rows)


def activate(
    conn: psycopg.Connection,
    document_id: str,
    document_version: str,
    *,
    tenant_id: str | None = None,
    generation_id: str | None = None,
    expected_acl_digest: str | None = None,
) -> ActivationResult:
    """Make a STAGING generation live (docs section 9.1/9.2/24), atomically.

    Post-write checks first: chunk count > 0, equal to what write_staging recorded, every chunk
    has a vector for the ACTIVE embedding. A failed check stores the generation as INDEX_FAILED.
    Then, in the same transaction:
    - if another generation of the SAME version is live, it is replaced: it becomes DELETED
      (replaced_by = this generation) and this one takes its state and latest flag. Nothing of
      the old generation is searchable after the commit.
    - otherwise the previous ACTIVE version becomes SUPERSEDED (is_latest=false) and this one
      ACTIVE (is_latest=true), on the document and all its chunks. If this version's
      effective_date is older than the current ACTIVE one it is stored as SUPERSEDED, not
      latest, and the result carries the flag `effective_date_older_than_active`.
    Activating an already ACTIVE generation is a no-op.
    `expected_acl_digest`: the ACL the caller intends now. A staging generation with another
    ACL is discarded and B_STALE_GENERATION is raised (it must never go live with old
    permissions).
    """
    tenant = resolve_tenant(conn, document_id, tenant_id)
    target = _target(conn, tenant, document_id, document_version, generation_id)
    conn.rollback()
    if target is None:
        _missing(document_id, document_version)
    gen = target[0]
    if expected_acl_digest is not None and target[1] == S.STAGING.value:
        if discard_stale_staging(conn, tenant, document_id, document_version, expected_acl_digest):
            raise_b(
                ErrorCode.B_STALE_GENERATION,
                f"{document_id} {document_version}: the staged generation has an older ACL than "
                "the one intended now and was discarded",
                stage=STAGE,
                document_id=document_id,
                document_version=document_version,
            )
    try:
        return _activate(conn, tenant, document_id, document_version, gen)
    except BException as exc:
        if exc.error.resulting_state == S.INDEX_FAILED and exc.error.stage == STAGE:
            # the transaction above rolled back; persist the failure now
            mark_staged_failed(conn, exc.error, tenant_id=tenant, generation_id=gen)
        raise


def _activate(
    conn: psycopg.Connection, tenant: str, document_id: str, document_version: str, gen: str
) -> ActivationResult:
    with conn.transaction():
        _lock(conn, tenant, document_id)
        key = (tenant, document_id, document_version)
        row = conn.execute(
            f"SELECT state, effective_date, chunk_count FROM documents WHERE {_GEN}", (*key, gen)
        ).fetchone()
        if row is None:
            _missing(document_id, document_version)
        state, effective, expected = S(row[0]), row[1], row[2]
        n_chunks = conn.execute(
            f"SELECT count(*) FROM chunks WHERE {_GEN}", (*key, gen)
        ).fetchone()[0]
        active = load_active(conn, fresh=True)
        if state == S.ACTIVE:
            return ActivationResult(
                document_id, document_version, S.ACTIVE, True, chunks=n_chunks, generation_id=gen
            )
        check_transition(
            state, S.ACTIVE, document_id=document_id, document_version=document_version
        )
        _post_write_checks(conn, key, gen, n_chunks, expected, active.column)

        replaced = conn.execute(
            "SELECT generation_id, state, is_latest FROM documents WHERE tenant_id = %s "
            "AND document_id = %s AND document_version = %s AND state IN ('ACTIVE', 'SUPERSEDED') "
            "AND generation_id <> %s",
            (*key, gen),
        ).fetchone()
        if replaced is not None:
            old_gen, old_state, old_latest = replaced[0], S(replaced[1]), replaced[2]
            check_transition(old_state, S.DELETED, document_id=document_id)
            _retire_generation(conn, key, old_gen, replaced_by=gen)
            check_transition(state, old_state, document_id=document_id)
            _set_generation(conn, key, gen, old_state, latest=old_latest)
            return ActivationResult(
                document_id, document_version, old_state, old_latest, None, n_chunks, [],
                generation_id=gen, previous_generation_id=old_gen,
            )  # fmt: skip

        current = conn.execute(
            "SELECT document_version, effective_date FROM documents "
            "WHERE tenant_id = %s AND document_id = %s AND state = %s AND document_version <> %s",
            (tenant, document_id, S.ACTIVE.value, document_version),
        ).fetchone()
        flags: list[str] = []
        if current is not None and _older(effective, current[1]):
            check_transition(state, S.SUPERSEDED, document_id=document_id)
            _set_generation(conn, key, gen, S.SUPERSEDED, latest=False)
            flags.append(FLAG_OLDER_THAN_ACTIVE)
            return ActivationResult(
                document_id, document_version, S.SUPERSEDED, False, None, n_chunks, flags,
                generation_id=gen,
            )  # fmt: skip
        superseded = None
        if current is not None:
            superseded = current[0]
            check_transition(S.ACTIVE, S.SUPERSEDED, document_id=document_id)
            _supersede_live(conn, tenant, document_id, superseded)
        _set_generation(conn, key, gen, S.ACTIVE, latest=True)
        return ActivationResult(
            document_id, document_version, S.ACTIVE, True, superseded, n_chunks, flags,
            generation_id=gen,
        )  # fmt: skip


def _older(new: date | None, current: date | None) -> bool:
    return new is not None and current is not None and new < current


def _post_write_checks(
    conn: psycopg.Connection,
    key: tuple[str, str, str],
    generation_id: str,
    n_chunks: int,
    expected: int | None,
    column: str = "embedding",
) -> None:
    problems = []
    if n_chunks == 0:
        problems.append("no chunks")
    if expected is not None and n_chunks != expected:
        problems.append(f"{n_chunks} chunks, {expected} were written")
    missing = conn.execute(  # `column` is "embedding" or "embedding_next": the ACTIVE vector
        f"SELECT count(*) FROM chunks WHERE {_GEN} AND {column} IS NULL", (*key, generation_id)
    ).fetchone()[0]
    if missing:
        problems.append(f"{missing} chunks without a vector")
    if problems:
        raise_b(
            ErrorCode.B_INDEX_WRITE_FAILED,
            "post-write check failed: " + "; ".join(problems),
            stage=STAGE,
            retryable=True,
            document_id=key[1],
            document_version=key[2],
            resulting_state=S.INDEX_FAILED,
        )


def _set_generation(
    conn: psycopg.Connection,
    key: tuple[str, str, str],
    generation_id: str,
    state: S,
    *,
    latest: bool,
) -> None:
    conn.execute(
        f"UPDATE documents SET state = %s, is_latest = %s WHERE {_GEN}",
        (state.value, latest, *key, generation_id),
    )
    conn.execute(
        f"UPDATE chunks SET status = %s, is_latest = %s WHERE {_GEN}",
        (state.value, latest, *key, generation_id),
    )


def _supersede_live(conn: psycopg.Connection, tenant: str, document_id: str, version: str) -> None:
    """The live (ACTIVE) generation of a version becomes SUPERSEDED, not latest."""
    gen = conn.execute(
        "SELECT generation_id FROM documents WHERE tenant_id = %s AND document_id = %s "
        "AND document_version = %s AND state = 'ACTIVE'",
        (tenant, document_id, version),
    ).fetchone()
    if gen is not None:
        _set_generation(conn, (tenant, document_id, version), gen[0], S.SUPERSEDED, latest=False)


def _retire_generation(
    conn: psycopg.Connection, key: tuple[str, str, str], generation_id: str, *, replaced_by: str
) -> None:
    conn.execute(
        "UPDATE documents SET state = 'DELETED', is_latest = false, deleted_at = now(), "
        f"replaced_by = %s WHERE {_GEN}",
        (replaced_by, *key, generation_id),
    )
    conn.execute(
        f"UPDATE chunks SET status = 'DELETED', is_latest = false WHERE {_GEN}",
        (*key, generation_id),
    )


# --- delete / purge -----------------------------------------------------------------------


class Deleted(list):
    """Versions deleted now (a list of version strings) plus `promoted`: the version that became
    ACTIVE again because the latest one was deleted, or None."""

    promoted: str | None = None


def delete(
    conn: psycopg.Connection,
    document_id: str,
    version: str | None = None,
    *,
    tenant_id: str | None = None,
) -> Deleted:
    """Set DELETED on one version (or all) and on its chunks, in one transaction. Gone from
    search at once; rows stay until `purge_deleted`. Already DELETED versions are skipped. Every
    generation of the version goes, staging ones included.
    Deleting the ACTIVE latest version of a document promotes, in the same transaction, the most
    recent non-deleted SUPERSEDED version back to ACTIVE + latest (newest effective_date, then
    newest ingest; it needs chunks with a vector for the active embedding). With none left the
    document has no searchable version. Deleting all versions never promotes.
    Returns the versions deleted now."""
    tenant = resolve_tenant(conn, document_id, tenant_id)
    conn.rollback()
    with conn.transaction():
        _lock(conn, tenant, document_id)
        sql = (
            "SELECT document_version, generation_id, state FROM documents "
            "WHERE tenant_id = %s AND document_id = %s"
        )
        args: list = [tenant, document_id]
        if version is not None:
            sql += " AND document_version = %s"
            args.append(version)
        rows = conn.execute(sql + " ORDER BY document_version, created_at", args).fetchall()
        if not rows:
            _missing(document_id, version)
        if version is not None and all(S(r[2]) == S.DELETED for r in rows):
            check_transition(
                S.DELETED, S.DELETED, document_id=document_id, document_version=version
            )
        deleted = Deleted()
        lost_latest = False
        for ver, gen, state in rows:
            if S(state) == S.DELETED:
                continue
            check_transition(S(state), S.DELETED, document_id=document_id, document_version=ver)
            lost_latest |= S(state) == S.ACTIVE
            key = (tenant, document_id, ver)
            conn.execute(
                "UPDATE documents SET state = 'DELETED', is_latest = false, deleted_at = now() "
                f"WHERE {_GEN}",
                (*key, gen),
            )
            conn.execute(
                f"UPDATE chunks SET status = 'DELETED', is_latest = false WHERE {_GEN}",
                (*key, gen),
            )
            if ver not in deleted:
                deleted.append(ver)
        if lost_latest and version is not None:
            deleted.promoted = _promote_previous(conn, tenant, document_id)
        return deleted


def _promote_previous(conn: psycopg.Connection, tenant: str, document_id: str) -> str | None:
    column = load_active(conn, fresh=True).column
    row = conn.execute(
        f"SELECT d.document_version, d.generation_id FROM documents d "
        f"WHERE d.tenant_id = %s AND d.document_id = %s AND d.state = 'SUPERSEDED' "
        f"AND EXISTS (SELECT 1 FROM chunks c WHERE c.tenant_id = d.tenant_id "
        f"AND c.document_id = d.document_id AND c.document_version = d.document_version "
        f"AND c.generation_id = d.generation_id) "
        f"AND NOT EXISTS (SELECT 1 FROM chunks c WHERE c.tenant_id = d.tenant_id "
        f"AND c.document_id = d.document_id AND c.document_version = d.document_version "
        f"AND c.generation_id = d.generation_id AND c.{column} IS NULL) "
        f"ORDER BY d.effective_date DESC NULLS LAST, d.created_at DESC, d.document_version DESC "
        f"LIMIT 1",
        (tenant, document_id),
    ).fetchone()
    if row is None:
        return None
    check_transition(S.SUPERSEDED, S.ACTIVE, document_id=document_id, document_version=row[0])
    _set_generation(conn, (tenant, document_id, row[0]), row[1], S.ACTIVE, latest=True)
    return row[0]


def purge_deleted(conn: psycopg.Connection, older_than_days: float) -> list[tuple[str, str]]:
    """Physically remove DELETED versions deleted more than `older_than_days` ago (parents and
    chunks go with them via ON DELETE CASCADE). Returns the (document_id, version) purged."""
    if older_than_days < 0:
        raise_b(ErrorCode.B_INPUT_INVALID, "older_than_days must be >= 0", stage=STAGE)
    candidates = conn.execute(
        "SELECT DISTINCT tenant_id, document_id FROM documents WHERE state = 'DELETED' "
        "AND deleted_at < now() - make_interval(secs => %s)",
        (older_than_days * 86400,),
    ).fetchall()
    conn.commit()
    purged: list[tuple[str, str]] = []
    for tenant, document_id in candidates:
        with conn.transaction():
            _lock(conn, tenant, document_id)
            rows = conn.execute(
                "DELETE FROM documents WHERE tenant_id = %s AND document_id = %s "
                "AND state = 'DELETED' AND deleted_at < now() - make_interval(secs => %s) "
                "RETURNING document_version",
                (tenant, document_id, older_than_days * 86400),
            ).fetchall()
            for (ver,) in rows:
                if (document_id, ver) not in purged:
                    purged.append((document_id, ver))
    return purged


# --- ACL ----------------------------------------------------------------------------------


def update_acl(
    conn: psycopg.Connection,
    document_id: str,
    new_acl: Sequence[str],
    *,
    tenant_id: str | None = None,
) -> int:
    """Replace access_control on the document rows and every chunk, bump acl_version and store
    the new acl_digest, in one transaction (docs 9.4). Applies to all versions, so a removed
    group loses old versions too. An empty list is rejected (deny by default means quarantine,
    not "everyone"). The generation_id is not recomputed (chunk ids stay); the next ingest of the
    same input is judged against the generation as stored. Returns the new acl_version of the
    latest-updated row."""
    acl = list(dict.fromkeys(g.strip() for g in new_acl if g and g.strip()))
    if not acl:
        raise_b(
            ErrorCode.B_ACL_MISSING,
            "new_acl is empty; refusing to change permissions",
            stage=STAGE,
            document_id=document_id,
        )
    tenant = resolve_tenant(conn, document_id, tenant_id)
    conn.rollback()
    with conn.transaction():
        _lock(conn, tenant, document_id)
        versions = conn.execute(
            "UPDATE documents SET access_control = %s, acl_digest = %s, "
            "acl_version = acl_version + 1 WHERE tenant_id = %s AND document_id = %s "
            "RETURNING acl_version",
            (acl, acl_digest(acl), tenant, document_id),
        ).fetchall()
        if not versions:
            _missing(document_id, None)
        conn.execute(
            "UPDATE chunks c SET access_control = d.access_control, acl_version = d.acl_version, "
            "metadata = c.metadata || jsonb_build_object("
            "'access_control', to_jsonb(d.access_control), 'acl_version', d.acl_version) "
            "FROM documents d WHERE c.tenant_id = d.tenant_id AND c.document_id = d.document_id "
            "AND c.document_version = d.document_version AND c.generation_id = d.generation_id "
            "AND d.tenant_id = %s AND d.document_id = %s",
            (tenant, document_id),
        )
        return max(v[0] for v in versions)


# --- reconcile ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Mismatch:
    document_id: str
    document_version: str
    kind: str
    detail: str


def reconcile(conn: psycopg.Connection) -> list[Mismatch]:
    """Nightly check (docs M5): for every ACTIVE document, chunk count equals what was written,
    no chunk lacks a vector, every chunk is ACTIVE + latest, and the ACL copies match the
    document row (and its acl_digest). Read-only; returns the mismatches (empty list = healthy)."""
    column = load_active(conn, fresh=True).column  # the vector that search uses must exist
    rows = conn.execute(
        "SELECT d.document_id, d.document_version, d.chunk_count, d.parent_count, d.is_latest, "
        "d.access_control, d.acl_version, "
        "count(c.chunk_id), "
        f"count(*) FILTER (WHERE c.chunk_id IS NOT NULL AND c.{column} IS NULL), "
        "count(*) FILTER (WHERE c.chunk_id IS NOT NULL AND c.status <> 'ACTIVE'), "
        "count(*) FILTER (WHERE c.chunk_id IS NOT NULL AND c.is_latest IS NOT TRUE), "
        "count(*) FILTER (WHERE c.chunk_id IS NOT NULL AND (c.access_control <> d.access_control "
        "OR c.acl_version <> d.acl_version OR c.tenant_id <> d.tenant_id)), "
        "(SELECT count(*) FROM parent_chunks p WHERE p.tenant_id = d.tenant_id "
        "AND p.document_id = d.document_id AND p.document_version = d.document_version "
        "AND p.generation_id = d.generation_id), d.acl_digest "
        "FROM documents d LEFT JOIN chunks c ON c.tenant_id = d.tenant_id "
        "AND c.document_id = d.document_id AND c.document_version = d.document_version "
        "AND c.generation_id = d.generation_id "
        "WHERE d.state = 'ACTIVE' GROUP BY d.tenant_id, d.document_id, d.document_version, "
        "d.generation_id, d.chunk_count, d.parent_count, d.is_latest, d.access_control, "
        "d.acl_version, d.acl_digest ORDER BY d.document_id, d.document_version"
    ).fetchall()
    conn.rollback()
    out: list[Mismatch] = []
    for (doc, ver, expected, expected_parents, latest, acl, _v, n, no_vec, not_active, not_latest,
         acl_bad, parents, digest) in rows:  # fmt: skip

        def add(kind: str, detail: str, doc=doc, ver=ver) -> None:
            out.append(Mismatch(doc, ver, kind, detail))

        if n == 0:
            add("no_chunks", "ACTIVE document has no chunks")
        elif expected is not None and n != expected:
            add("chunk_count", f"{n} chunks present, {expected} were written")
        if expected_parents is not None and parents != expected_parents:
            add("parent_count", f"{parents} parents present, {expected_parents} were written")
        if no_vec:
            add("missing_vector", f"{no_vec} chunks without a vector")
        if not_active:
            add("chunk_status", f"{not_active} chunks are not ACTIVE")
        if not latest or not_latest:
            add("is_latest", "ACTIVE document or its chunks not marked latest")
        if acl_bad:
            add("acl_drift", f"{acl_bad} chunks differ from the document row (ACL/tenant)")
        if digest != acl_digest(acl):
            add("acl_digest", "acl_digest does not match the stored access_control")
    return out
