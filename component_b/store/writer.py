"""M4 writer, step 1: write a document version as STAGING in one transaction.

All-or-nothing: either the documents row, every parent and every child exist (status STAGING,
invisible to search), or nothing does. Promotion to ACTIVE is a separate lifecycle step.
"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import psycopg
from pgvector import Vector
from psycopg.types.json import Jsonb

from component_b.contracts import (
    FAILED_STATES,
    DocumentState,
    EmbeddedChunk,
    EnrichedDocument,
    ErrorCode,
    ParentChunk,
)
from component_b.errors import BException, raise_b

STAGE = "M4_writer"
INITIAL_ACL_VERSION = 1


@dataclass(frozen=True)
class WriteResult:
    outcome: str  # "staged" | "duplicate"
    state: DocumentState
    parents: int
    chunks: int


def advisory_key(document_id: str) -> int:
    """Stable signed 64-bit key for pg_advisory_xact_lock (same on every process)."""
    return int.from_bytes(hashlib.sha256(document_id.encode()).digest()[:8], "big", signed=True)


def existing_version(
    conn: psycopg.Connection, document_id: str, document_version: str
) -> tuple[str, DocumentState] | None:
    """(content_hash, state) of a stored version, or None."""
    row = conn.execute(
        "SELECT content_hash, state FROM documents "
        "WHERE document_id = %s AND document_version = %s",
        (document_id, document_version),
    ).fetchone()
    return None if row is None else (row[0], DocumentState(row[1]))


def check_version(
    conn: psycopg.Connection, document_id: str, document_version: str, content_hash: str
) -> DocumentState | None:
    """None if the version is new; its state if it is a duplicate; B_VERSION_CONFLICT if the
    same version was stored with different content."""
    found = existing_version(conn, document_id, document_version)
    if found is None:
        return None
    stored_hash, state = found
    if state in FAILED_STATES:
        return None  # a failed attempt never counts as a stored version: a re-ingest replaces it
    if stored_hash != content_hash:
        raise_b(
            ErrorCode.B_VERSION_CONFLICT,
            f"{document_id} {document_version} already exists with a different content_hash",
            stage=STAGE,
            document_id=document_id,
            document_version=document_version,
        )
    return state


def _insert_document(
    cur: psycopg.Cursor,
    doc: EnrichedDocument,
    chunker_version: str,
    parent_count: int,
    chunk_count: int,
) -> None:
    cur.execute(
        "INSERT INTO documents (document_id, document_version, tenant_id, content_hash, state, "
        "is_latest, access_control, acl_version, trust_level, doc_type, title, effective_date, "
        "chunker_version, parent_count, chunk_count) "
        "VALUES (%s,%s,%s,%s,%s,false,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
        "ON CONFLICT DO NOTHING",
        (
            doc.document_id,
            doc.document_version,
            doc.tenant_id,
            doc.content_hash,
            DocumentState.STAGING.value,
            doc.access_control,
            INITIAL_ACL_VERSION,
            doc.trust_level.value,
            doc.doc_type,
            doc.title,
            doc.effective_date,
            chunker_version,
            parent_count,
            chunk_count,
        ),
    )


def _insert_parents(
    cur: psycopg.Cursor, doc: EnrichedDocument, parents: Sequence[ParentChunk]
) -> None:
    cur.executemany(
        "INSERT INTO parent_chunks (parent_id, document_id, document_version, tenant_id, text, "
        "section_path, page_start, page_end) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) "
        "ON CONFLICT DO NOTHING",
        [
            (
                p.parent_id,
                p.document_id,
                p.document_version,
                doc.tenant_id,
                p.text,
                p.section_path,
                p.page_start,
                p.page_end,
            )
            for p in parents
        ],
    )


def _insert_chunks(
    cur: psycopg.Cursor,
    doc: EnrichedDocument,
    by_column: Mapping[str, Sequence[EmbeddedChunk]],
) -> None:
    """One row per chunk with the vector(s) of every embedding being written: `embedding` (the
    built-in model) and/or `embedding_next`, each with its own version."""
    current = {c.chunk_id: c for c in by_column.get("embedding", ())}
    nxt = {c.chunk_id: c for c in by_column.get("embedding_next", ())}
    primary = next(iter(by_column.values()))
    rows = []
    for c in primary:
        cur_c, nxt_c = current.get(c.chunk_id), nxt.get(c.chunk_id)
        rows.append(
            (
                c.chunk_id,
                c.parent_id,
                c.document_id,
                c.document_version,
                doc.tenant_id,
                c.text,
                c.context_header,
                c.chunk_type.value,
                c.section_path,
                c.page_start,
                c.page_end,
                None if c.locator is None else Jsonb(c.locator.model_dump(mode="json")),
                c.char_start,
                c.char_end,
                c.ordinal,
                c.token_count,
                c.text_hash,
                Jsonb(json.loads(c.metadata.model_dump_json())),
                doc.access_control,
                INITIAL_ACL_VERSION,
                DocumentState.STAGING.value,
                None if cur_c is None else Vector(cur_c.vector),
                None if cur_c is None else cur_c.embedding_version,
                None if nxt_c is None else Vector(nxt_c.vector),
                None if nxt_c is None else nxt_c.embedding_version,
                c.chunker_version,
            )
        )
    cur.executemany(
        "INSERT INTO chunks (chunk_id, parent_id, document_id, document_version, tenant_id, text, "
        "context_header, chunk_type, section_path, page_start, page_end, locator, char_start, "
        "char_end, ordinal, token_count, text_hash, metadata, access_control, acl_version, "
        "status, is_latest, embedding, embedding_version, embedding_next, "
        "embedding_next_version, chunker_version) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,false,"
        "%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
        rows,
    )


def _by_column(
    embedded: Sequence[EmbeddedChunk] | Mapping[str, Sequence[EmbeddedChunk]],
) -> dict[str, list[EmbeddedChunk]]:
    """A plain list is the built-in embedding (column `embedding`); a mapping is column -> chunks
    for each embedding written (the active one, plus the pending one during a backfill)."""
    if isinstance(embedded, Mapping):
        out = {col: list(chunks) for col, chunks in embedded.items()}
    else:
        out = {"embedding": list(embedded)}
    unknown = set(out) - {"embedding", "embedding_next"}
    ids = [[c.chunk_id for c in chunks] for chunks in out.values()]
    if unknown or not out or any(i != ids[0] for i in ids):
        raise ValueError("embeddings must be for known columns and cover the same chunks")
    return out


def write_staging(
    conn: psycopg.Connection,
    doc: EnrichedDocument,
    parents: Sequence[ParentChunk],
    embedded: Sequence[EmbeddedChunk] | Mapping[str, Sequence[EmbeddedChunk]],
) -> WriteResult:
    """Insert the version as STAGING in ONE transaction, under a per-document advisory lock.

    - Same version + same content_hash: nothing is written, outcome "duplicate".
    - Same version + different content_hash: raises B_VERSION_CONFLICT.
    - A earlier QUARANTINED / EMBED_FAILED / INDEX_FAILED row of this version is replaced.
    - Any other failure rolls everything back and raises B_INDEX_WRITE_FAILED (retryable). The
      message names the error class only: database errors can quote row data (document text).
    Tenant and ACL are taken from the enriched document, never from the chunk objects.
    `embedded` is a list (built-in embedding) or {column: chunks} for several embeddings.
    """
    by_column = _by_column(embedded)
    children = next(iter(by_column.values()))
    if not children:
        raise_b(
            ErrorCode.B_INDEX_WRITE_FAILED,
            "no chunks to write",
            stage=STAGE,
            document_id=doc.document_id,
            document_version=doc.document_version,
            resulting_state=DocumentState.INDEX_FAILED,
        )
    chunker_version = children[0].chunker_version
    try:
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (advisory_key(doc.document_id),))
            state = check_version(conn, doc.document_id, doc.document_version, doc.content_hash)
            if state is not None:
                return WriteResult("duplicate", state, 0, 0)
            conn.execute(
                "DELETE FROM documents WHERE document_id = %s AND document_version = %s "
                "AND state = ANY(%s)",
                (
                    doc.document_id,
                    doc.document_version,
                    [st.value for st in FAILED_STATES],
                ),
            )
            with conn.cursor() as cur:
                _insert_document(cur, doc, chunker_version, len(parents), len(children))
                _insert_parents(cur, doc, parents)
                _insert_chunks(cur, doc, by_column)
    except BException:
        raise
    except Exception as exc:  # noqa: BLE001 - everything else is a failed write
        raise_b(
            ErrorCode.B_INDEX_WRITE_FAILED,
            f"{type(exc).__name__} (sqlstate {getattr(exc, 'sqlstate', None)})",
            stage=STAGE,
            retryable=True,
            document_id=doc.document_id,
            document_version=doc.document_version,
            resulting_state=DocumentState.INDEX_FAILED,
        )
    return WriteResult("staged", DocumentState.STAGING, len(parents), len(children))
