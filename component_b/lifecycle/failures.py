"""Failed documents are rows, not just exceptions (docs/component_b.md section 8).

QUARANTINED (bad metadata or no ACL), EMBED_FAILED and INDEX_FAILED are stored in `documents`
with the error code, a message and a timestamp. The message never contains document text: it is
built from ids, stage names and exception class names. These rows have no searchable chunks; a
re-ingest of the same version replaces them (see `write_staging`).
"""

from dataclasses import dataclass
from datetime import datetime

import psycopg

from component_b.contracts import FAILED_STATES, BError, DocumentState, ErrorCode
from component_b.errors import raise_b
from component_b.store.writer import advisory_key

from .states import check_transition

STAGE = "M5_lifecycle"
MAX_MESSAGE_CHARS = 500
# states a failure can be recorded over: nothing, an earlier failure, or a version that was
# staged and then failed its post-write check
_OVERWRITABLE = (*(s.value for s in FAILED_STATES), DocumentState.STAGING.value)


@dataclass(frozen=True)
class FailedDocument:
    document_id: str
    document_version: str
    state: DocumentState
    error_code: str
    error_message: str
    error_stage: str | None
    retryable: bool | None
    failed_at: datetime


def record_failure(
    conn: psycopg.Connection,
    error: BError,
    *,
    from_state: DocumentState,
    tenant_id: str,
    document_id: str,
    document_version: str,
    content_hash: str,
    access_control: list[str] | None = None,
    trust_level: str | None = None,
    doc_type: str | None = None,
    title: str | None = None,
    effective_date=None,
    chunker_version: str | None = None,
) -> bool:
    """Store a failure as the document's state. Returns False (and writes nothing) when the
    version already exists in a live state (ACTIVE, SUPERSEDED, DELETED): a failed attempt must
    never disturb a stored version. `from_state` is where the pipeline was; the move to
    `error.resulting_state` must be in the state machine."""
    to_state = error.resulting_state
    if to_state not in FAILED_STATES:
        raise_b(
            ErrorCode.B_INVALID_TRANSITION,
            f"{to_state} is not a failure state",
            stage=STAGE,
            document_id=document_id,
            document_version=document_version,
        )
    check_transition(
        from_state, to_state, document_id=document_id, document_version=document_version
    )
    message = (error.message or "")[:MAX_MESSAGE_CHARS]
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (advisory_key(document_id),))
        written = conn.execute(
            "INSERT INTO documents (document_id, document_version, tenant_id, content_hash, state, "
            "is_latest, access_control, acl_version, trust_level, doc_type, title, effective_date, "
            "chunker_version, error_code, error_message, error_stage, error_retryable, failed_at) "
            "VALUES (%(id)s, %(ver)s, %(tenant)s, %(hash)s, %(state)s, false, %(acl)s, 1, "
            "%(trust)s, %(type)s, %(title)s, %(eff)s, %(chunker)s, %(code)s, %(msg)s, %(stage)s, "
            "%(retry)s, now()) "
            "ON CONFLICT (document_id, document_version) DO UPDATE SET "
            "state = EXCLUDED.state, content_hash = EXCLUDED.content_hash, "
            "access_control = EXCLUDED.access_control, trust_level = EXCLUDED.trust_level, "
            "doc_type = EXCLUDED.doc_type, title = EXCLUDED.title, "
            "effective_date = EXCLUDED.effective_date, chunker_version = EXCLUDED.chunker_version, "
            "error_code = EXCLUDED.error_code, error_message = EXCLUDED.error_message, "
            "error_stage = EXCLUDED.error_stage, error_retryable = EXCLUDED.error_retryable, "
            "failed_at = now(), is_latest = false "
            "WHERE documents.state = ANY(%(overwritable)s) RETURNING 1",
            {
                "id": document_id,
                "ver": document_version,
                "tenant": tenant_id,
                "hash": content_hash,
                "state": to_state.value,
                "acl": list(access_control or []),
                "trust": trust_level,
                "type": doc_type,
                "title": title,
                "eff": effective_date,
                "chunker": chunker_version,
                "code": str(error.error_code),
                "msg": message,
                "stage": error.stage,
                "retry": error.retryable,
                "overwritable": list(_OVERWRITABLE),
            },
        ).fetchone()
        if written is None:
            return False
        # chunks of a version that was staged and then failed must not stay "STAGING" forever
        conn.execute(
            "UPDATE chunks SET status = %s, is_latest = false "
            "WHERE document_id = %s AND document_version = %s",
            (to_state.value, document_id, document_version),
        )
    return True


def list_failed(conn: psycopg.Connection, tenant_id: str) -> list[FailedDocument]:
    """Documents of one tenant that are QUARANTINED, EMBED_FAILED or INDEX_FAILED, newest first.
    Admin function (needs the documents table); the search facade role cannot call it."""
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise_b(ErrorCode.B_INVALID_REQUEST, "tenant_id is required", stage=STAGE)
    rows = conn.execute(
        "SELECT document_id, document_version, state, error_code, error_message, error_stage, "
        "error_retryable, failed_at FROM documents WHERE tenant_id = %s AND state = ANY(%s) "
        "ORDER BY failed_at DESC, document_id, document_version",
        (tenant_id, [s.value for s in FAILED_STATES]),
    ).fetchall()
    conn.rollback()
    return [
        FailedDocument(r[0], r[1], DocumentState(r[2]), r[3], r[4], r[5], r[6], r[7]) for r in rows
    ]


def mark_staged_failed(conn: psycopg.Connection, error: BError) -> None:
    """A STAGING version failed its post-write check: the version becomes INDEX_FAILED (with
    error_code/message/timestamp) and its chunks stop being STAGING. Used by `activate`."""
    document_id, version = error.document_id, error.document_version
    check_transition(
        DocumentState.STAGING, DocumentState.INDEX_FAILED,
        document_id=document_id, document_version=version,
    )  # fmt: skip
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (advisory_key(document_id),))
        done = conn.execute(
            "UPDATE documents SET state = 'INDEX_FAILED', is_latest = false, error_code = %s, "
            "error_message = %s, error_stage = %s, error_retryable = %s, failed_at = now() "
            "WHERE document_id = %s AND document_version = %s AND state = 'STAGING' RETURNING 1",
            (
                str(error.error_code),
                (error.message or "")[:MAX_MESSAGE_CHARS],
                error.stage,
                error.retryable,
                document_id,
                version,
            ),
        ).fetchone()
        if done:
            conn.execute(
                "UPDATE chunks SET status = 'INDEX_FAILED', is_latest = false "
                "WHERE document_id = %s AND document_version = %s",
                (document_id, version),
            )
