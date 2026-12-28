"""M4 writer, step 1: write a document version as STAGING in one transaction.

All-or-nothing: either the documents row, every parent and every child exist (status STAGING,
invisible to search), or nothing does. Promotion to ACTIVE is a separate lifecycle step.
"""

import hashlib
import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

import psycopg
from pgvector import Vector
from psycopg.types.json import Jsonb

from component_b.chunker import chunk_with_origins, exact_digest
from component_b.contracts import (
    FAILED_STATES,
    ChunkOrigin,
    DocumentState,
    EmbeddedChunk,
    EnrichedDocument,
    ErrorCode,
    Generation,
    ParentChunk,
)
from component_b.errors import BException, raise_b

log = logging.getLogger("component_b.store")
STAGE = "M4_writer"
INITIAL_ACL_VERSION = 1


@dataclass(frozen=True)
class WriteResult:
    outcome: str  # "staged" | "duplicate"
    state: DocumentState
    parents: int
    chunks: int
    previous_generation_id: str | None = None  # the live generation this one will replace


def advisory_key(tenant_id: str, document_id: str) -> int:
    """Stable signed 64-bit key for pg_advisory_xact_lock (same on every process). The tenant is
    part of the key: the same document_id in two tenants is two documents."""
    raw = f"{tenant_id}\x1f{document_id}".encode()
    return int.from_bytes(hashlib.sha256(raw).digest()[:8], "big", signed=True)


LIVE_STATES = (DocumentState.ACTIVE, DocumentState.SUPERSEDED)


@dataclass(frozen=True)
class StoredGeneration:
    generation_id: str
    state: DocumentState
    source_ingested_at: datetime | None
    replaced_by: str | None


@dataclass(frozen=True)
class Decision:
    """What to do with an incoming generation of (tenant, document, version).
    kind "new": stage it; "duplicate": the same generation is already stored in `state`."""

    kind: str
    state: DocumentState | None = None
    previous_generation_id: str | None = None  # the live generation it will replace, if any


def stored_generations(
    conn: psycopg.Connection, tenant_id: str, document_id: str, document_version: str
) -> list[StoredGeneration]:
    rows = conn.execute(
        "SELECT generation_id, state, source_ingested_at, replaced_by FROM documents "
        "WHERE tenant_id = %s AND document_id = %s AND document_version = %s "
        "ORDER BY created_at, generation_id",
        (tenant_id, document_id, document_version),
    ).fetchall()
    return [StoredGeneration(r[0], DocumentState(r[1]), r[2], r[3]) for r in rows]


def decide(
    stored: Sequence[StoredGeneration],
    gen: Generation,
    *,
    tenant_id: str,
    document_id: str,
    document_version: str,
) -> Decision:
    """Pure decision table (docs section 24.3), applied to the generations already stored:

    1. the same generation is live (ACTIVE/SUPERSEDED): duplicate.
    2. an input older (provenance.ingested_at) than the live or staged generation, or a replaced
       generation whose input is not strictly newer than everything stored for the version:
       B_STALE_GENERATION. An older generation is never reactivated by retry.
    3. the same generation is STAGING, or was deleted on purpose: duplicate (resume / no-op).
    4. anything else is a new generation that replaces the live one atomically on activation.
       A replaced generation that passes rule 2 (a strictly newer input) is staged again.
    """
    same = next((g for g in stored if g.generation_id == gen.generation_id), None)
    live = next((g for g in stored if g.state in LIVE_STATES and g is not same), None)
    previous = live.generation_id if live else None
    if same is not None and same.state in LIVE_STATES:
        return Decision("duplicate", same.state, previous)
    others = [g for g in stored if g is not same and g.source_ingested_at is not None]
    pending = [g for g in others if g.state in (*LIVE_STATES, DocumentState.STAGING)]
    stale = any(gen.source_ingested_at < g.source_ingested_at for g in pending)
    # A manifest-only change keeps A's ingested_at, so "not older" is not enough to bring back a
    # generation that was already replaced (even if its replacement was deleted since).
    if same is not None and same.state == DocumentState.DELETED and same.replaced_by is not None:
        stale = stale or any(gen.source_ingested_at <= g.source_ingested_at for g in others)
    if stale:
        raise_b(
            ErrorCode.B_STALE_GENERATION,
            f"{document_id} {document_version}: this input (ingested "
            f"{gen.source_ingested_at.isoformat()}) is older than, or was already replaced by, "
            "what is stored; refusing to replace newer data",
            stage=STAGE,
            document_id=document_id,
            document_version=document_version,
        )
    if same is not None and same.state == DocumentState.STAGING:
        return Decision("duplicate", DocumentState.STAGING, previous)
    if same is not None and same.state == DocumentState.DELETED and same.replaced_by is None:
        return Decision("duplicate", DocumentState.DELETED, previous)
    return Decision("new", None, previous)


def check_generation(
    conn: psycopg.Connection, doc: EnrichedDocument, *, lock: bool = False
) -> Decision:
    """Decision for `doc` against what is stored. With lock=False (the cheap early check before
    embedding) the answer can be out of date; write_staging repeats it under the lock."""
    if lock:
        conn.execute(
            "SELECT pg_advisory_xact_lock(%s)", (advisory_key(doc.tenant_id, doc.document_id),)
        )
    return decide(
        stored_generations(conn, doc.tenant_id, doc.document_id, doc.document_version),
        doc.generation,
        tenant_id=doc.tenant_id,
        document_id=doc.document_id,
        document_version=doc.document_version,
    )


def _insert_document(
    cur: psycopg.Cursor,
    doc: EnrichedDocument,
    chunker_version: str,
    parent_count: int,
    chunk_count: int,
) -> None:
    g = doc.generation
    cur.execute(
        "INSERT INTO documents (tenant_id, document_id, document_version, generation_id, "
        "original_content_hash, protected_digest, acl_digest, policy_digest, embedding_version, "
        "representation_id, source_ingested_at, state, is_latest, access_control, acl_version, "
        "trust_level, doc_type, title, effective_date, chunker_version, parent_count, "
        "chunk_count) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,false,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            doc.tenant_id,
            doc.document_id,
            doc.document_version,
            g.generation_id,
            g.original_content_hash,
            g.protected_digest,
            g.acl_digest,
            g.policy_digest,
            g.embedding_version,
            g.representation_id,
            g.source_ingested_at,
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
        "INSERT INTO parent_chunks (parent_id, document_id, document_version, tenant_id, "
        "generation_id, text, section_path, page_start, page_end) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        [
            (
                p.parent_id,
                p.document_id,
                p.document_version,
                doc.tenant_id,
                doc.generation.generation_id,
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
                doc.generation.generation_id,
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
        "INSERT INTO chunks (chunk_id, parent_id, document_id, document_version, tenant_id, "
        "generation_id, text, context_header, chunk_type, section_path, page_start, page_end, "
        "locator, char_start, "
        "char_end, ordinal, token_count, text_hash, metadata, access_control, acl_version, "
        "status, is_latest, embedding, embedding_version, embedding_next, "
        "embedding_next_version, chunker_version) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,false,"
        "%s,%s,%s,%s,%s)",
        rows,
    )


def _origins_for(
    doc: EnrichedDocument,
    children: Sequence[EmbeddedChunk],
    origins: Sequence[ChunkOrigin] | None,
) -> list[ChunkOrigin]:
    """Every chunk is stored with the source map of exactly its text, or nothing is stored."""
    if origins is None:  # deterministic: rebuild them from the document
        origins = chunk_with_origins(doc)[2]
    by_id = {o.chunk_id: o for o in origins}
    for c in children:
        o = by_id.get(c.chunk_id)
        if (
            o is None
            or o.exact_digest != exact_digest(c.text)
            or o.generation_id != doc.generation.generation_id
        ):
            raise_b(
                ErrorCode.B_SOURCE_MAP_AMBIGUOUS,
                f"chunk {c.chunk_id} has no source map matching its text",
                stage=STAGE,
                document_id=doc.document_id,
                document_version=doc.document_version,
                resulting_state=DocumentState.INDEX_FAILED,
            )
    return [by_id[c.chunk_id] for c in children]


def _insert_origins(cur: psycopg.Cursor, origins: Sequence[ChunkOrigin]) -> None:
    cur.executemany(
        "INSERT INTO chunk_origins (chunk_id, schema_version, exact_digest, origin) "
        "VALUES (%s,%s,%s,%s)",
        [
            (o.chunk_id, o.schema_version, o.exact_digest, Jsonb(o.model_dump(mode="json")))
            for o in origins
        ],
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
    *,
    origins: Sequence[ChunkOrigin] | None = None,
) -> WriteResult:
    """Insert the generation as STAGING in ONE transaction, under a per-(tenant, document)
    advisory lock. The decision table is `decide` (docs section 24.3):

    - the same generation is already stored (live, staged, or deleted on purpose): nothing is
      written, outcome "duplicate".
    - the input is older than the live generation: raises B_STALE_GENERATION.
    - otherwise it is a new generation. Staging rows of OTHER generations of this version are
      discarded (they may carry an old ACL: a crash after staging must never activate them), and
      so are earlier failed rows and an earlier replaced copy of this very generation.
    - Any other failure rolls everything back and raises B_INDEX_WRITE_FAILED (retryable). The
      message names the error class only: database errors can quote row data (document text).
    Tenant and ACL are taken from the enriched document, never from the chunk objects.
    `embedded` is a list (built-in embedding) or {column: chunks} for several embeddings.
    Each chunk's ChunkOrigin is written in the same transaction (`origins`, else rebuilt).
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
    origins = _origins_for(doc, children, origins)
    try:
        with conn.transaction():
            decision = check_generation(conn, doc, lock=True)
            if decision.kind == "duplicate":
                return WriteResult(
                    "duplicate", decision.state, 0, 0, decision.previous_generation_id
                )
            discarded = conn.execute(
                "DELETE FROM documents WHERE tenant_id = %s AND document_id = %s "
                "AND document_version = %s AND (state = 'STAGING' OR state = ANY(%s) "
                "OR (generation_id = %s AND state = 'DELETED' AND replaced_by IS NOT NULL)) "
                "RETURNING generation_id, state",
                (
                    doc.tenant_id,
                    doc.document_id,
                    doc.document_version,
                    [st.value for st in FAILED_STATES],
                    doc.generation.generation_id,
                ),
            ).fetchall()
            for gen_id, state in discarded:
                if state == "STAGING":
                    log.warning(
                        "discarded staging generation %s of %s %s: a new generation replaces it",
                        gen_id,
                        doc.document_id,
                        doc.document_version,
                    )
            with conn.cursor() as cur:
                _insert_document(cur, doc, chunker_version, len(parents), len(children))
                _insert_parents(cur, doc, parents)
                _insert_chunks(cur, doc, by_column)
                _insert_origins(cur, origins)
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
    return WriteResult(
        "staged",
        DocumentState.STAGING,
        len(parents),
        len(children),
        decision.previous_generation_id,
    )
