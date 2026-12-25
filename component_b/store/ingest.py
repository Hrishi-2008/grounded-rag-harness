"""Offline pipeline: A's record -> M1 enrich -> M2 chunk -> M3 embed -> M4 write_staging."""

from dataclasses import dataclass

from component_b.a_schema import NormalizedDocument
from component_b.chunker import chunk
from component_b.config import DEFAULT_ADAPTER_CONFIG, AdapterConfig
from component_b.contracts import DocumentState, ErrorCode, IngestionManifest
from component_b.embedder import (
    EmbedderConfig,
    EmbeddingCache,
    EmbeddingModel,
    EmbedStats,
    embed_chunks,
)
from component_b.metadata.enrich import enrich

from .cache import PostgresEmbeddingCache
from .db import connect
from .writer import check_version, write_staging


@dataclass(frozen=True)
class IngestResult:
    document_id: str
    document_version: str
    state: DocumentState
    outcome: str  # "staged" | "duplicate"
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
    cache: EmbeddingCache | None = None,
    adapter_config: AdapterConfig = DEFAULT_ADAPTER_CONFIG,
    embedder_config: EmbedderConfig | None = None,
) -> IngestResult:
    """Run the offline pipeline and return the final state (STAGING, or the stored state for a
    duplicate). M1/M3 failures raise BException (quarantine / EMBED_FAILED are not persisted yet).
    Same version + same content_hash is a no-op; different content_hash is B_VERSION_CONFLICT.
    """
    owns_cache = cache is None
    cache = PostgresEmbeddingCache(dsn) if cache is None else cache
    conn = connect(dsn)
    try:
        # Cheap early check so a duplicate never pays for embedding. write_staging re-checks
        # under the advisory lock, which is the authoritative one.
        state = check_version(
            conn, record.document_id, record.document_version, record.content_hash
        )
        conn.rollback()
        if state is not None:
            return _duplicate(record.document_id, record.document_version, state)

        doc = enrich(record, manifest, adapter_config)
        parents, children = chunk(doc)
        stats = EmbedStats()
        kwargs = {"config": embedder_config} if embedder_config else {}
        embedded = embed_chunks(children, model=model, cache=cache, stats=stats, **kwargs)
        result = write_staging(conn, doc, parents, embedded)
        if result.outcome == "duplicate":
            return _duplicate(doc.document_id, doc.document_version, result.state)
        return IngestResult(
            doc.document_id,
            doc.document_version,
            result.state,
            "staged",
            parents=result.parents,
            chunks=result.chunks,
            embed_stats=stats,
        )
    finally:
        conn.close()
        if owns_cache:
            cache.close()  # type: ignore[attr-defined]


def _duplicate(document_id: str, version: str, state: DocumentState) -> IngestResult:
    return IngestResult(
        document_id,
        version,
        state,
        "duplicate",
        code=ErrorCode.B_DUPLICATE_VERSION,
        message=f"{document_id} {version} already ingested with the same content_hash; no-op",
    )
