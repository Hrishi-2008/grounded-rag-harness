"""M5 Version / Re-Index Manager: activate, delete, purge, update_acl, reconcile.

Every state-changing function runs in ONE transaction and takes the per-document advisory lock
first, so it cannot race another upload, delete or ACL change of the same document. Search
filters on `status`/`is_latest`, so a commit is the moment a change becomes visible, all at once.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date

import psycopg

from component_b.contracts import DocumentState, ErrorCode
from component_b.errors import BException, raise_b
from component_b.store.embedding_config import load_active
from component_b.store.writer import advisory_key

from .failures import mark_staged_failed
from .states import check_transition

STAGE = "M5_lifecycle"
FLAG_OLDER_THAN_ACTIVE = "effective_date_older_than_active"

S = DocumentState


def _lock(conn: psycopg.Connection, document_id: str) -> None:
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (advisory_key(document_id),))


def _missing(document_id: str, version: str | None) -> None:
    raise_b(
        ErrorCode.B_INPUT_INVALID,
        f"no such document: {document_id}" + (f" {version}" if version else ""),
        stage=STAGE,
        document_id=document_id,
        document_version=version,
    )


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


def activate(conn: psycopg.Connection, document_id: str, document_version: str) -> ActivationResult:
    """Make a STAGING version live (docs section 9.1/9.2), atomically.

    Post-write checks first: chunk count > 0, equal to what write_staging recorded, every chunk
    has a vector. Then, in the same transaction, the previous ACTIVE version becomes SUPERSEDED
    (is_latest=false) and this one ACTIVE (is_latest=true), on the document and all its chunks.
    If this version's effective_date is older than the current ACTIVE one it is stored as
    SUPERSEDED, not latest, and the result carries the flag `effective_date_older_than_active`.
    Activating an already ACTIVE version is a no-op.
    """
    try:
        return _activate(conn, document_id, document_version)
    except BException as exc:
        if exc.error.resulting_state == S.INDEX_FAILED and exc.error.stage == STAGE:
            mark_staged_failed(conn, exc.error)  # the transaction above rolled back; persist now
        raise


def _activate(
    conn: psycopg.Connection, document_id: str, document_version: str
) -> ActivationResult:
    with conn.transaction():
        _lock(conn, document_id)
        row = conn.execute(
            "SELECT state, effective_date, chunk_count FROM documents "
            "WHERE document_id = %s AND document_version = %s",
            (document_id, document_version),
        ).fetchone()
        if row is None:
            _missing(document_id, document_version)
        state, effective, expected = S(row[0]), row[1], row[2]
        n_chunks = conn.execute(
            "SELECT count(*) FROM chunks WHERE document_id = %s AND document_version = %s",
            (document_id, document_version),
        ).fetchone()[0]
        active = load_active(conn, fresh=True)
        if state == S.ACTIVE:
            return ActivationResult(document_id, document_version, S.ACTIVE, True, chunks=n_chunks)
        check_transition(
            state, S.ACTIVE, document_id=document_id, document_version=document_version
        )
        _post_write_checks(conn, document_id, document_version, n_chunks, expected, active.column)

        current = conn.execute(
            "SELECT document_version, effective_date FROM documents "
            "WHERE document_id = %s AND state = %s AND document_version <> %s",
            (document_id, S.ACTIVE.value, document_version),
        ).fetchone()
        flags: list[str] = []
        if current is not None and _older(effective, current[1]):
            check_transition(state, S.SUPERSEDED, document_id=document_id)
            _set_version(conn, document_id, document_version, S.SUPERSEDED, latest=False)
            flags.append(FLAG_OLDER_THAN_ACTIVE)
            return ActivationResult(
                document_id, document_version, S.SUPERSEDED, False, None, n_chunks, flags
            )
        superseded = None
        if current is not None:
            superseded = current[0]
            check_transition(S.ACTIVE, S.SUPERSEDED, document_id=document_id)
            _set_version(conn, document_id, superseded, S.SUPERSEDED, latest=False)
        _set_version(conn, document_id, document_version, S.ACTIVE, latest=True)
        return ActivationResult(
            document_id, document_version, S.ACTIVE, True, superseded, n_chunks, flags
        )


def _older(new: date | None, current: date | None) -> bool:
    return new is not None and current is not None and new < current


def _post_write_checks(
    conn: psycopg.Connection,
    document_id: str,
    version: str,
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
        f"SELECT count(*) FROM chunks WHERE document_id = %s AND document_version = %s "
        f"AND {column} IS NULL",
        (document_id, version),
    ).fetchone()[0]
    if missing:
        problems.append(f"{missing} chunks without a vector")
    if problems:
        raise_b(
            ErrorCode.B_INDEX_WRITE_FAILED,
            "post-write check failed: " + "; ".join(problems),
            stage=STAGE,
            retryable=True,
            document_id=document_id,
            document_version=version,
            resulting_state=S.INDEX_FAILED,
        )


def _set_version(
    conn: psycopg.Connection, document_id: str, version: str, state: S, *, latest: bool
) -> None:
    where = "document_id = %s AND document_version = %s"
    conn.execute(
        f"UPDATE documents SET state = %s, is_latest = %s WHERE {where}",
        (state.value, latest, document_id, version),
    )
    conn.execute(
        f"UPDATE chunks SET status = %s, is_latest = %s WHERE {where}",
        (state.value, latest, document_id, version),
    )


# --- delete / purge -----------------------------------------------------------------------


class Deleted(list):
    """Versions deleted now (a list of version strings) plus `promoted`: the version that became
    ACTIVE again because the latest one was deleted, or None."""

    promoted: str | None = None


def delete(conn: psycopg.Connection, document_id: str, version: str | None = None) -> Deleted:
    """Set DELETED on one version (or all) and on its chunks, in one transaction. Gone from
    search at once; rows stay until `purge_deleted`. Already DELETED versions are skipped.
    Deleting the ACTIVE latest version of a document promotes, in the same transaction, the most
    recent non-deleted SUPERSEDED version back to ACTIVE + latest (newest effective_date, then
    newest ingest; it needs chunks with a vector for the active embedding). With none left the
    document has no searchable version. Deleting all versions never promotes.
    Returns the versions deleted now."""
    with conn.transaction():
        _lock(conn, document_id)
        sql = "SELECT document_version, state FROM documents WHERE document_id = %s"
        args: list = [document_id]
        if version is not None:
            sql += " AND document_version = %s"
            args.append(version)
        rows = conn.execute(sql + " ORDER BY document_version", args).fetchall()
        if not rows:
            _missing(document_id, version)
        deleted = Deleted()
        lost_latest = False
        for ver, state in rows:
            if S(state) == S.DELETED and version is None:
                continue
            check_transition(S(state), S.DELETED, document_id=document_id, document_version=ver)
            lost_latest |= S(state) == S.ACTIVE
            conn.execute(
                "UPDATE documents SET state = 'DELETED', is_latest = false, deleted_at = now() "
                "WHERE document_id = %s AND document_version = %s",
                (document_id, ver),
            )
            conn.execute(
                "UPDATE chunks SET status = 'DELETED', is_latest = false "
                "WHERE document_id = %s AND document_version = %s",
                (document_id, ver),
            )
            deleted.append(ver)
        if lost_latest and version is not None:
            deleted.promoted = _promote_previous(conn, document_id)
        return deleted


def _promote_previous(conn: psycopg.Connection, document_id: str) -> str | None:
    column = load_active(conn, fresh=True).column
    row = conn.execute(
        f"SELECT d.document_version FROM documents d WHERE d.document_id = %s "
        f"AND d.state = 'SUPERSEDED' AND EXISTS (SELECT 1 FROM chunks c "
        f"WHERE c.document_id = d.document_id AND c.document_version = d.document_version) "
        f"AND NOT EXISTS (SELECT 1 FROM chunks c WHERE c.document_id = d.document_id "
        f"AND c.document_version = d.document_version AND c.{column} IS NULL) "
        f"ORDER BY d.effective_date DESC NULLS LAST, d.created_at DESC, d.document_version DESC "
        f"LIMIT 1",
        (document_id,),
    ).fetchone()
    if row is None:
        return None
    check_transition(S.SUPERSEDED, S.ACTIVE, document_id=document_id, document_version=row[0])
    _set_version(conn, document_id, row[0], S.ACTIVE, latest=True)
    return row[0]


def purge_deleted(conn: psycopg.Connection, older_than_days: float) -> list[tuple[str, str]]:
    """Physically remove DELETED versions deleted more than `older_than_days` ago (parents and
    chunks go with them via ON DELETE CASCADE). Returns the (document_id, version) purged."""
    if older_than_days < 0:
        raise_b(ErrorCode.B_INPUT_INVALID, "older_than_days must be >= 0", stage=STAGE)
    candidates = conn.execute(
        "SELECT DISTINCT document_id FROM documents WHERE state = 'DELETED' "
        "AND deleted_at < now() - make_interval(secs => %s)",
        (older_than_days * 86400,),
    ).fetchall()
    conn.commit()
    purged: list[tuple[str, str]] = []
    for (document_id,) in candidates:
        with conn.transaction():
            _lock(conn, document_id)
            rows = conn.execute(
                "DELETE FROM documents WHERE document_id = %s AND state = 'DELETED' "
                "AND deleted_at < now() - make_interval(secs => %s) RETURNING document_version",
                (document_id, older_than_days * 86400),
            ).fetchall()
            purged += [(document_id, r[0]) for r in rows]
    return purged


# --- ACL ----------------------------------------------------------------------------------


def update_acl(conn: psycopg.Connection, document_id: str, new_acl: Sequence[str]) -> int:
    """Replace access_control on the document rows and every chunk, bump acl_version, in one
    transaction (docs 9.4). Applies to all versions, so a removed group loses old versions too.
    An empty list is rejected (deny by default means quarantine, not "everyone"). Returns the
    new acl_version of the latest-updated row."""
    acl = list(dict.fromkeys(g.strip() for g in new_acl if g and g.strip()))
    if not acl:
        raise_b(
            ErrorCode.B_ACL_MISSING,
            "new_acl is empty; refusing to change permissions",
            stage=STAGE,
            document_id=document_id,
        )
    with conn.transaction():
        _lock(conn, document_id)
        versions = conn.execute(
            "UPDATE documents SET access_control = %s, acl_version = acl_version + 1 "
            "WHERE document_id = %s RETURNING acl_version",
            (acl, document_id),
        ).fetchall()
        if not versions:
            _missing(document_id, None)
        conn.execute(
            "UPDATE chunks c SET access_control = d.access_control, acl_version = d.acl_version, "
            "metadata = c.metadata || jsonb_build_object("
            "'access_control', to_jsonb(d.access_control), 'acl_version', d.acl_version) "
            "FROM documents d WHERE c.document_id = d.document_id "
            "AND c.document_version = d.document_version AND d.document_id = %s",
            (document_id,),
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
    document row. Read-only; returns the mismatches (empty list = healthy)."""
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
        "(SELECT count(*) FROM parent_chunks p WHERE p.document_id = d.document_id "
        "AND p.document_version = d.document_version) "
        "FROM documents d LEFT JOIN chunks c ON c.document_id = d.document_id "
        "AND c.document_version = d.document_version "
        "WHERE d.state = 'ACTIVE' GROUP BY d.document_id, d.document_version "
        "ORDER BY d.document_id, d.document_version"
    ).fetchall()
    conn.rollback()
    out: list[Mismatch] = []
    for (doc, ver, expected, expected_parents, latest, _acl, _v, n, no_vec, not_active, not_latest,
         acl_bad, parents) in rows:  # fmt: skip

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
    return out
