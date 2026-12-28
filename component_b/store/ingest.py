"""Offline pipeline: A record -> M1 enrich -> M2 chunk -> M3 embed -> M4 stage -> M5 activate."""

import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass

from typing import Any

from component_b import telemetry
from component_b.a_schema import NormalizedDocument
from component_b.adapters import LoadedDelivery, load_delivery, receipt_from_ingest
from component_b.chunker import build_origins, chunk_sources
from component_b.config import DEFAULT_ADAPTER_CONFIG, AdapterConfig
from component_b.contracts import (
    FAILED_STATES,
    BError,
    DocumentState,
    ErrorCode,
    IngestionManifest,
)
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
from .writer import check_generation, write_staging


@dataclass(frozen=True)
class IngestResult:
    """Outcome of one `ingest` call.

    status: "activated"   a new generation is live (first one of this version, or a new version)
            "replaced"    a changed generation of an already stored version replaced the live one
            "duplicate"   the same generation is already stored: nothing was written
            "rejected"    refused or failed; `error` says why (only with raise_errors=False)
            "quarantined" not indexable (no ACL, bad metadata), stored as QUARANTINED (idem)
    """

    document_id: str
    document_version: str
    state: DocumentState | None
    status: str
    generation_id: str | None = None
    previous_generation_id: str | None = None
    error: BError | None = None
    is_latest: bool | None = None
    flags: tuple[str, ...] = ()
    superseded_version: str | None = None
    parents: int = 0
    chunks: int = 0
    code: ErrorCode | None = None  # B_DUPLICATE_VERSION for a no-op
    message: str | None = None
    embed_stats: EmbedStats | None = None

    @property
    def outcome(self) -> str:
        """Older name: "activated" (also for a replacement), "duplicate" or the failure status."""
        return "activated" if self.status == "replaced" else self.status


def ingest(
    record: NormalizedDocument,
    manifest: IngestionManifest,
    dsn: str | None = None,
    *,
    model: EmbeddingModel | None = None,
    next_model: EmbeddingModel | None = None,
    representation_id: str | None = None,
    raise_errors: bool = True,
    cache: EmbeddingCache | None = None,
    adapter_config: AdapterConfig = DEFAULT_ADAPTER_CONFIG,
    embedder_config: EmbedderConfig | None = None,
) -> IngestResult:
    """Run the offline pipeline M1 -> M2 -> M3 -> M4 -> M5 and return the result.

    Order (docs section 24): M1 validates FIRST (tenant match, completed, security passed, ACL
    resolved, trusted manifest) and computes the generation identity. Only then is a duplicate
    or version decision made, on the generation (tenant, document, version, protected text, ACL,
    policy, chunker and embedding version), never on A's original-bytes hash:
    - the same generation is live: "duplicate", nothing written (a generation stuck in STAGING by
      a crash is activated without re-embedding: it carries the ACL it was staged with, which is
      the ACL intended now, or it would be another generation).
    - another generation of the same version is live: the new one is staged and replaces it in
      one transaction ("replaced"); a changed ACL or policy cuts off the old access at once and
      reuses cached embeddings.
    - the input is older than the live generation (provenance.ingested_at): B_STALE_GENERATION.
    Staging rows of other generations (possibly with an old ACL) are discarded.
    Vectors are written for the ACTIVE embedding version and, while a re-embedding backfill is
    running, also for the pending one (`write_targets`). `model` is the built-in model;
    `next_model` replaces the loaded model of an `embedding_next` target (tests).
    `representation_id` is A's representation descriptor once A sends one; None until then.
    A QUARANTINED / EMBED_FAILED / INDEX_FAILED outcome is stored in `documents` (error_code,
    message without document text, timestamp). Errors are raised as BException; with
    raise_errors=False they come back as IngestResult(status="rejected" | "quarantined", error=).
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
    call_status, error_code, result = "ok", None, None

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
            targets = write_targets(conn)  # ACTIVE (+ pending) embedding versions
            conn.rollback()
            # 1. validate and resolve everything B decides on, before any version decision
            with stage("M1_enrich"):
                doc = enrich(
                    record,
                    manifest,
                    adapter_config,
                    embedding_version=targets[0].version,
                    representation_id=representation_id,
                )
            gen = doc.generation
            # 2. cheap early decision, so a duplicate never pays for chunking and embedding.
            #    write_staging repeats it under the advisory lock, which is the authoritative one.
            decision = check_generation(conn, doc)
            conn.rollback()
            if decision.kind == "duplicate" and decision.state != DocumentState.STAGING:
                result = _duplicate(doc, decision.state, decision.previous_generation_id)
                return result
            if decision.kind == "duplicate":  # staged by an earlier run that did not finish
                with stage("M5_activate"):
                    activation = activate(
                        conn,
                        doc.document_id,
                        doc.document_version,
                        tenant_id=doc.tenant_id,
                        generation_id=gen.generation_id,
                        expected_acl_digest=gen.acl_digest,
                    )
                result = _activated(activation)
                return result

            with stage("M2_chunk"):
                parents, children, sources = chunk_sources(doc)
                pipeline_state = DocumentState.CHUNKED
                origins = build_origins(doc, children, sources)  # refuses before embedding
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
                written = write_staging(conn, doc, parents, by_column, origins=origins)
            pipeline_state = DocumentState.STAGING
            if written.outcome == "duplicate" and written.state != DocumentState.STAGING:
                result = _duplicate(doc, written.state, written.previous_generation_id)
                return result
            with stage("M5_activate"):
                activation = activate(
                    conn,
                    doc.document_id,
                    doc.document_version,
                    tenant_id=doc.tenant_id,
                    generation_id=gen.generation_id,
                    expected_acl_digest=gen.acl_digest,
                )
            result = _activated(activation, parents=len(parents), chunks=len(embedded), stats=stats)
            return result
    except BException as exc:
        call_status, error_code = "error", str(exc.error_code)
        _persist_failure(conn, exc, record, manifest, doc, pipeline_state)
        if raise_errors:
            raise
        result = _failed(record, doc, exc.error)
        return result
    except Exception as exc:
        call_status, error_code = "error", type(exc).__name__
        raise
    finally:
        conn.close()
        for c in caches:
            c.close()
        st = result.embed_stats if result else None
        telemetry.log_call(
            "ingest",
            **ids,
            status=call_status,
            outcome=result.status if result else None,
            state=str(result.state) if result and result.state else None,
            chunks=result.chunks if result else None,
            generation_id=result.generation_id if result else None,
            cache_hit_rate=round(st.hit_rate, 3) if st else None,
            stage_ms=timings,
            took_ms=int((time.perf_counter() - started) * 1000),
            **({"error_code": error_code} if error_code else {}),
        )


@dataclass(frozen=True)
class DeliveryIngestResult:
    """Result of the application-level Component A Delivery -> B ingestion workflow."""

    delivery: LoadedDelivery
    ingest_result: IngestResult
    receipt: dict[str, Any] | None = None


def ingest_delivery(
    payload: str | bytes | dict[str, Any],
    manifest: IngestionManifest,
    dsn: str | None = None,
    *,
    model: EmbeddingModel | None = None,
    next_model: EmbeddingModel | None = None,
    raise_errors: bool = True,
    cache: EmbeddingCache | None = None,
    adapter_config: AdapterConfig = DEFAULT_ADAPTER_CONFIG,
    embedder_config: EmbedderConfig | None = None,
) -> DeliveryIngestResult:
    """Validate a Component A Delivery, ingest it with its representation_id, and build its Receipt.

    - Rejects IntakeNotice, malformed Delivery envelopes, and mismatched digests BEFORE calling
      `ingest()` (never indexes rejected or non-indexable intake records).
    - Passes `loaded.representation_id` into `ingest()` so generation & origin records stay bound.
    - Generates `component-a.receipt/1` via `receipt_from_ingest()` whenever `representation_id` is
      present (`None` only for backward-compatible raw NormalizedDocument v1.0 inputs).
    - Never fabricates a success receipt: `raise_errors=True` propagates `BException`, while
      `raise_errors=False` emits a failure/rejection receipt carrying B's error code.
    """
    loaded = load_delivery(payload)
    result = ingest(
        loaded.document,
        manifest,
        dsn,
        model=model,
        next_model=next_model,
        representation_id=loaded.representation_id,
        raise_errors=raise_errors,
        cache=cache,
        adapter_config=adapter_config,
        embedder_config=embedder_config,
    )
    receipt = (
        receipt_from_ingest(loaded.representation_id, loaded.document.tenant_id, result)
        if loaded.representation_id is not None
        else None
    )
    return DeliveryIngestResult(delivery=loaded, ingest_result=result, receipt=receipt)


def _activated(a, *, parents: int = 0, chunks: int = 0, stats: EmbedStats | None = None):
    return IngestResult(
        a.document_id,
        a.document_version,
        a.state,
        "replaced" if a.previous_generation_id else "activated",
        generation_id=a.generation_id,
        previous_generation_id=a.previous_generation_id,
        parents=parents,
        chunks=chunks or a.chunks,
        is_latest=a.is_latest,
        flags=tuple(a.flags),
        superseded_version=a.superseded_version,
        embed_stats=stats,
    )


def _duplicate(doc, state: DocumentState, previous: str | None) -> IngestResult:
    return IngestResult(
        doc.document_id,
        doc.document_version,
        state,
        "duplicate",
        generation_id=doc.generation.generation_id,
        previous_generation_id=previous,
        code=ErrorCode.B_DUPLICATE_VERSION,
        message=(
            f"{doc.document_id} {doc.document_version} generation "
            f"{doc.generation.generation_id[:12]} is already stored; no-op"
        ),
    )


def _failed(record, doc, error: BError) -> IngestResult:
    quarantined = error.resulting_state == DocumentState.QUARANTINED
    return IngestResult(
        record.document_id,
        record.document_version,
        error.resulting_state,
        "quarantined" if quarantined else "rejected",
        generation_id=doc.generation.generation_id if doc else None,
        code=error.error_code,
        message=error.message,
        error=error,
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
            generation=doc.generation if doc is not None else None,
            access_control=list(doc.access_control) if doc is not None else [],
            trust_level=str(manifest.trust_level) if manifest.trust_level else None,
            doc_type=doc.doc_type if doc is not None else manifest.doc_type,
            title=doc.title if doc is not None else None,
            effective_date=doc.effective_date if doc is not None else manifest.effective_date,
        )
    except Exception:  # noqa: BLE001
        logging.getLogger("component_b.calls").exception("could not persist failure state")
