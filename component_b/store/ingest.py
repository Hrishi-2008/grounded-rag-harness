"""Offline pipeline: A record -> M1 enrich -> M2 chunk -> M3 embed -> M4 stage -> M5 activate."""

import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass

from component_b import telemetry
from component_b.a_schema import NormalizedDocument
from component_b.chunker import chunk
from component_b.config import DEFAULT_ADAPTER_CONFIG, AdapterConfig
from component_b.contracts import FAILED_STATES, DocumentState, ErrorCode, IngestionManifest
from component_b.embedder import (
    EmbedderConfig,
    EmbeddingCache,
    EmbeddingModel,
    EmbedStats,
    embed_chunks,
)
from component_b.embedder.model import named_model
from component_b.errors import BException
from component_b.metadata.enrich import enrich

from .cache import PostgresEmbeddingCache
from .db import connect
from .embedding_config import COLUMN_CURRENT, ActiveEmbedding, write_targets
from .writer import check_version, write_staging


@dataclass(frozen=True)
class IngestResult:
    document_id: str
    document_version: str
    state: DocumentState
    outcome: str  # "activated" | "duplicate"
    is_latest: bool | None = None
    flags: tuple[str, ...] = ()
    superseded_version: str | None = None
    parents: int = 0
    chunks: int = 0
    code: ErrorCode | None = None  # B_DUPLICATE_VERSION for a no-op
    message: str | None = None
    embed_stats: EmbedStats | None = None


def ingest(
    record: NormalizedDocument,
    manifest: IngestionManifest,
    dsn: str | None = None,
    *,
    model: EmbeddingModel | None = None,
    next_model: EmbeddingModel | None = None,
    cache: EmbeddingCache | None = None,
    adapter_config: AdapterConfig = DEFAULT_ADAPTER_CONFIG,
    embedder_config: EmbedderConfig | None = None,
) -> IngestResult:
    """Run the offline pipeline M1 -> M2 -> M3 -> M4 -> M5 and return the final state: ACTIVE
    (latest), or SUPERSEDED with a flag when the version is older than the current ACTIVE one.
    Vectors are written for the ACTIVE embedding version and, while a re-embedding backfill is
    running, also for the pending one (`write_targets`). `model` is the built-in model;
    `next_model` replaces the loaded model of an `embedding_next` target (tests).
    A QUARANTINED / EMBED_FAILED / INDEX_FAILED outcome is stored in `documents` (error_code,
    message without document text, timestamp) before the BException is re-raised.
    Same version + same content_hash is a no-op (B_DUPLICATE_VERSION info), except that a version
    stuck in STAGING (crash between write and activate) is activated without re-embedding.
    Different content_hash is B_VERSION_CONFLICT.
    """
    from component_b.lifecycle import activate  # lazy: lifecycle imports this package

    ids = {
        "request_id": record.ingestion_id,  # one id per ingestion job
        "trace_id": record.trace_id,  # A's trace id: joins A's and B's logs
        "tenant_id": record.tenant_id,
        "document_id": record.document_id,
        "document_version": record.document_version,
    }
    timings: dict[str, int] = {}
    started = time.perf_counter()
    status, error_code, result = "ok", None, None

    @contextmanager
    def stage(name: str):
        t0 = time.perf_counter()
        with telemetry.span(f"b.ingest.{name}", **ids):
            try:
                yield
            finally:
                timings[name] = int((time.perf_counter() - t0) * 1000)

    caches: list[PostgresEmbeddingCache] = []  # per-target caches that we own
    conn = connect(dsn)
    pipeline_state = DocumentState.RECEIVED  # where the pipeline is, for a failure record
    doc = None
    try:
        with telemetry.span("b.ingest", **ids):
            # Cheap early check so a duplicate never pays for embedding. write_staging re-checks
            # under the advisory lock, which is the authoritative one.
            rec = record
            state = check_version(conn, rec.document_id, rec.document_version, rec.content_hash)
            conn.rollback()
            if state == DocumentState.STAGING:
                with stage("M5_activate"):
                    result = _activated(activate(conn, rec.document_id, rec.document_version))
                return result
            if state is not None:
                result = _duplicate(rec.document_id, rec.document_version, state)
                return result

            with stage("M1_enrich"):
                doc = enrich(record, manifest, adapter_config)
            pipeline_state = DocumentState.RECEIVED
            with stage("M2_chunk"):
                parents, children = chunk(doc)
            pipeline_state = DocumentState.CHUNKED
            targets = write_targets(conn)  # ACTIVE (+ pending) embedding versions
            conn.rollback()
            stats = EmbedStats()
            kwargs = {"config": embedder_config} if embedder_config else {}
            by_column: dict[str, list] = {}
            with stage("M3_embed"):
                for t in targets:
                    if cache is not None:
                        t_cache = cache  # keys include the version, so sharing is safe
                    else:
                        t_cache = PostgresEmbeddingCache(dsn, version=t.version)
                        caches.append(t_cache)
                    by_column[t.column] = embed_chunks(
                        children,
                        model=_model_for(t, model, next_model),
                        cache=t_cache,
                        version=t.version,
                        dimension=t.dim,
                        stats=stats,
                        **kwargs,
                    )
            embedded = by_column[targets[0].column]
            pipeline_state = DocumentState.EMBEDDED
            with stage("M4_write_staging"):
                written = write_staging(conn, doc, parents, by_column)
            pipeline_state = DocumentState.STAGING
            if written.outcome == "duplicate" and written.state != DocumentState.STAGING:
                result = _duplicate(doc.document_id, doc.document_version, written.state)
                return result
            with stage("M5_activate"):
                activation = activate(conn, doc.document_id, doc.document_version)
            result = _activated(activation, parents=len(parents), chunks=len(embedded), stats=stats)
            return result
    except BException as exc:
        status, error_code = "error", str(exc.error_code)
        _persist_failure(conn, exc, record, manifest, doc, pipeline_state)
        raise
    except Exception as exc:
        status, error_code = "error", type(exc).__name__
        raise
    finally:
        conn.close()
        for c in caches:
            c.close()
        st = result.embed_stats if result else None
        telemetry.log_call(
            "ingest",
            **ids,
            status=status,
            outcome=result.outcome if result else None,
            state=str(result.state) if result else None,
            chunks=result.chunks if result else None,
            cache_hit_rate=round(st.hit_rate, 3) if st else None,
            stage_ms=timings,
            took_ms=int((time.perf_counter() - started) * 1000),
            **({"error_code": error_code} if error_code else {}),
        )


def _activated(a, *, parents: int = 0, chunks: int = 0, stats: EmbedStats | None = None):
    return IngestResult(
        a.document_id,
        a.document_version,
        a.state,
        "activated",
        parents=parents,
        chunks=chunks or a.chunks,
        is_latest=a.is_latest,
        flags=tuple(a.flags),
        superseded_version=a.superseded_version,
        embed_stats=stats,
    )


def _duplicate(document_id: str, version: str, state: DocumentState) -> IngestResult:
    return IngestResult(
        document_id,
        version,
        state,
        "duplicate",
        code=ErrorCode.B_DUPLICATE_VERSION,
        message=f"{document_id} {version} already ingested with the same content_hash; no-op",
    )


def _model_for(
    target: ActiveEmbedding, model: EmbeddingModel | None, next_model: EmbeddingModel | None
) -> EmbeddingModel | None:
    """Model for one write target. None means the built-in default (`get_model()`)."""
    if target.column == COLUMN_CURRENT:
        return model
    return next_model if next_model is not None else named_model(target.model, target.revision)


def _persist_failure(conn, exc: BException, record, manifest, doc, from_state) -> None:
    """Store QUARANTINED / EMBED_FAILED / INDEX_FAILED in `documents`. Never raises: a problem
    while persisting must not hide the original error."""
    error = exc.error
    if error.resulting_state not in FAILED_STATES:
        return
    if error.stage == "M5_lifecycle":
        return  # activate() already stored it (mark_staged_failed)
    from component_b.lifecycle import record_failure  # lazy: lifecycle imports this package

    try:
        conn.rollback()
        record_failure(
            conn,
            error,
            from_state=from_state,
            tenant_id=record.tenant_id,
            document_id=record.document_id,
            document_version=record.document_version,
            content_hash=record.content_hash,
            access_control=list(doc.access_control) if doc is not None else [],
            trust_level=str(manifest.trust_level) if manifest.trust_level else None,
            doc_type=doc.doc_type if doc is not None else manifest.doc_type,
            title=doc.title if doc is not None else None,
            effective_date=doc.effective_date if doc is not None else manifest.effective_date,
        )
    except Exception:  # noqa: BLE001
        logging.getLogger("component_b.calls").exception("could not persist failure state")
