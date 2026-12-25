"""M6 permission-aware search facade: the ONLY read path into B's tables.

Rules enforced here (docs/component_b.md sections 4 M6 and 10):
- No valid SearchContext -> B_CONTEXT_REQUIRED, and no query runs.
- The permission filter (tenant, ACL overlap, status, latest, embedding version) is built by this
  module in `_permission_sql`. Nothing in a request can change it; optional filters only add
  AND-conditions. Unknown filter keys (e.g. `access_control`) are rejected.
- Parameterised SQL only; no caller text is ever concatenated into SQL.
- After fetching, tenant and ACL are checked again in Python; a mismatch is dropped and logged as
  a security alert. How many rows were dropped is never returned to the caller.
- Vector and keyword results are never fused (Component C does RRF).
"""

import logging
import math
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any, TypeVar

import psycopg
from pgvector import Vector
from pydantic import ValidationError

from component_b.contracts import (
    BError,
    ChunkRecord,
    DocumentState,
    ErrorCode,
    HealthStatus,
    ParentChunk,
    SearchContext,
    SearchFilters,
    SearchResponse,
    SearchResult,
    SearchType,
)
from component_b.embedder import DIMENSION, embed_query
from component_b.embedder import embedder as _embedder
from component_b.errors import BException

from . import db

STAGE = "M6_facade"
MAX_IDS = 200
MAX_NEIGHBORS = 20
HNSW_MAX_SCAN_TUPLES = 100_000

security_log = logging.getLogger("component_b.security")
audit_log = logging.getLogger("component_b.audit")

T = TypeVar("T")

__all__ = [
    "embed_query",
    "get_chunks",
    "get_neighbors",
    "get_parent",
    "health",
    "keyword_search",
    "vector_search",
]

CHUNK_COLUMNS = (
    "chunk_id, parent_id, document_id, document_version, tenant_id, text, context_header, "
    "chunk_type, section_path, page_start, page_end, locator, char_start, char_end, ordinal, "
    "token_count, text_hash, metadata, access_control, acl_version, status, is_latest, "
    "embedding_version, chunker_version"
)
_QUALIFIED = ", ".join(f"chunks.{c.strip()}" for c in CHUNK_COLUMNS.split(","))
_NCOLS = len(CHUNK_COLUMNS.split(","))
_COLNAMES = [c.strip() for c in CHUNK_COLUMNS.split(",")]


def active_embedding_version() -> str:
    """The embedding version being served (same value ingestion stamps on new chunks)."""
    return _embedder.EMBEDDING_VERSION


# --- request checks -----------------------------------------------------------------------


def _error(code: ErrorCode, message: str, *, retryable: bool = False) -> BException:
    return BException(BError(error_code=code, message=message, retryable=retryable, stage=STAGE))


def _require_context(ctx: object) -> SearchContext:
    """Reject anything that is not a complete, trusted SearchContext before any query runs."""
    if not isinstance(ctx, SearchContext):
        raise _error(ErrorCode.B_CONTEXT_REQUIRED, "a SearchContext is required")
    principals = [p for p in (ctx.principals or []) if isinstance(p, str) and p.strip()]
    if not principals or len(principals) != len(ctx.principals):
        raise _error(ErrorCode.B_CONTEXT_REQUIRED, "ctx.principals must be non-empty strings")
    if not ctx.tenant_id or not ctx.tenant_id.strip():
        raise _error(ErrorCode.B_CONTEXT_REQUIRED, "ctx.tenant_id is required")
    if not ctx.request_id or not isinstance(ctx.deadline_ms, int) or ctx.deadline_ms <= 0:
        raise _error(ErrorCode.B_CONTEXT_REQUIRED, "ctx.request_id and ctx.deadline_ms required")
    return ctx


def _parse_filters(filters: SearchFilters | Mapping[str, Any] | None) -> SearchFilters:
    """Filters can only narrow. Unknown keys (access_control, tenant_id, status...) are rejected."""
    if filters is None:
        return SearchFilters()
    raw = filters.model_dump() if isinstance(filters, SearchFilters) else filters
    if not isinstance(raw, Mapping):
        raise _error(ErrorCode.B_INVALID_REQUEST, "filters must be a mapping or SearchFilters")
    try:
        return SearchFilters.model_validate(dict(raw))
    except ValidationError as exc:
        keys = sorted({".".join(str(x) for x in e["loc"]) for e in exc.errors()})
        raise _error(ErrorCode.B_INVALID_REQUEST, f"invalid filters: {', '.join(keys)}") from None


def _check_k(k: object) -> int:
    if isinstance(k, bool) or not isinstance(k, int) or not 1 <= k <= 200:
        raise _error(ErrorCode.B_INVALID_REQUEST, "k must be an integer from 1 to 200")
    return k


# --- SQL building (the permission filter lives here and nowhere else) ----------------------


def _permission_sql(
    ctx: SearchContext, version: str, include_superseded: bool
) -> tuple[str, list[Any]]:
    """tenant AND ACL overlap AND status AND latest AND embedding version.

    `include_superseded` only adds SUPERSEDED (older, kept) versions of documents the caller may
    already read. It never touches the tenant or ACL conditions.
    """
    sql = (
        "chunks.tenant_id = %s AND chunks.access_control && %s::text[] "
        "AND (chunks.status = 'ACTIVE' OR (chunks.status = 'SUPERSEDED' AND %s)) "
        "AND (chunks.is_latest OR %s) AND chunks.embedding_version = %s"
    )
    return sql, [
        ctx.tenant_id,
        list(ctx.principals),
        include_superseded,
        include_superseded,
        version,
    ]


def _filter_sql(f: SearchFilters) -> tuple[str, list[Any]]:
    parts: list[str] = []
    params: list[Any] = []
    if f.doc_type:
        parts.append("chunks.metadata->>'doc_type' = ANY(%s)")
        params.append(list(f.doc_type))
    if f.trust_level:
        parts.append("chunks.metadata->>'trust_level' = ANY(%s)")
        params.append([t.value for t in f.trust_level])
    if f.effective_on is not None:
        parts.append("(chunks.metadata->>'effective_date')::date <= %s")
        params.append(f.effective_on)
    return "".join(f" AND {p}" for p in parts), params


def _where(ctx: SearchContext, version: str, f: SearchFilters) -> tuple[str, list[Any]]:
    perm, perm_params = _permission_sql(ctx, version, f.include_superseded)
    extra, extra_params = _filter_sql(f)
    return perm + extra, perm_params + extra_params


# --- execution ------------------------------------------------------------------------------


def _run(ctx: SearchContext, work: Callable[[psycopg.Connection], T]) -> T:
    """One read-only transaction with statement_timeout = ctx.deadline_ms."""
    try:
        with db.connect() as conn, conn.transaction():
            conn.execute(
                "SELECT set_config('statement_timeout', %s, true)", (str(ctx.deadline_ms),)
            )
            return work(conn)
    except psycopg.errors.QueryCanceled:
        raise _error(
            ErrorCode.B_TIMEOUT, f"query exceeded {ctx.deadline_ms} ms", retryable=True
        ) from None
    except psycopg.OperationalError as exc:
        raise _error(
            ErrorCode.B_BACKEND_UNAVAILABLE, f"database unavailable: {exc}", retryable=True
        ) from None
    except psycopg.Error as exc:
        raise _error(
            ErrorCode.B_BACKEND_UNAVAILABLE, f"database error: {type(exc).__name__}", retryable=True
        ) from None


def _verified(ctx: SearchContext, version: str, include_superseded: bool, rows: Sequence[tuple]):
    """Second line of defence: re-check tenant, ACL, status, latest and embedding version in
    Python. A row that fails is dropped and raised as a security alert (it should never happen).
    Returns (kept rows, number dropped); the number is for the audit log only."""
    principals = set(ctx.principals)
    kept, dropped = [], 0
    for row in rows:
        r = dict(zip(_COLNAMES, row[:_NCOLS], strict=True))
        allowed_status = r["status"] == "ACTIVE" or (
            include_superseded and r["status"] == "SUPERSEDED"
        )
        ok = (
            r["tenant_id"] == ctx.tenant_id
            and bool(principals & set(r["access_control"] or []))
            and allowed_status
            and (r["is_latest"] or include_superseded)
            and r["embedding_version"] == version
        )
        if ok:
            kept.append(row)
        else:
            dropped += 1
            security_log.error(
                "SECURITY ALERT: row failed the facade re-check and was dropped "
                "request_id=%s tenant=%s chunk_id=%s row_tenant=%s",
                ctx.request_id,
                ctx.tenant_id,
                r["chunk_id"],
                r["tenant_id"],
            )
    return kept, dropped


def _record(row: tuple) -> ChunkRecord:
    r = dict(zip(_COLNAMES, row[:_NCOLS], strict=True))
    try:
        return ChunkRecord.model_validate(
            {
                **{
                    k: r[k]
                    for k in (
                        "chunk_id",
                        "parent_id",
                        "document_id",
                        "document_version",
                        "tenant_id",
                        "text",
                        "context_header",
                        "chunk_type",
                        "section_path",
                        "page_start",
                        "page_end",
                        "locator",
                        "char_start",
                        "char_end",
                        "ordinal",
                        "token_count",
                        "text_hash",
                        "metadata",
                        "chunker_version",
                        "is_latest",
                        "embedding_version",
                    )
                },  # fmt: skip
                "status": DocumentState(r["status"]),
            }
        )
    except ValidationError:
        raise _error(
            ErrorCode.B_BACKEND_UNAVAILABLE,
            f"stored chunk {r['chunk_id']} does not match the contract",
        ) from None


def _audit(ctx, kind, filters, ids, dropped) -> None:
    audit_log.info(
        "search request_id=%s kind=%s tenant=%s principals=%s filters=%s returned=%s "
        "dropped_by_recheck=%s",
        ctx.request_id,
        kind,
        ctx.tenant_id,
        list(ctx.principals),
        filters.model_dump(mode="json"),
        ids,
        dropped,
    )


def _response(ctx, kind, version, ranked, started) -> SearchResponse:
    results = [
        SearchResult(rank=i, score=score, chunk=_record(row))
        for i, (row, score) in enumerate(ranked, start=1)
    ]
    return SearchResponse(
        request_id=ctx.request_id,
        search_type=kind,
        index_version=version,
        results=results,
        returned=len(results),
        filtered_out_by_acl=None,  # never revealed to the caller; see the audit log
        took_ms=int((time.perf_counter() - started) * 1000),
        status="ok",
    )


# --- search ---------------------------------------------------------------------------------


def vector_search(
    ctx: SearchContext,
    query_vector: Sequence[float],
    k: int = 30,
    filters: SearchFilters | Mapping[str, Any] | None = None,
    *,
    embedding_version: str | None = None,
) -> SearchResponse:
    """Nearest chunks by cosine similarity (score = 1 - cosine distance), best first.

    `embedding_version` is the version the vector was made with (what `embed_query` used); if
    given and different from the active one, or if the dimension differs, the call fails with
    B_EMBEDDING_VERSION_MISMATCH.
    """
    ctx = _require_context(ctx)
    f, k = _parse_filters(filters), _check_k(k)
    version = active_embedding_version()
    vec = _check_vector(query_vector, embedding_version, version)
    started = time.perf_counter()
    where, params = _where(ctx, version, f)
    sql = (
        f"SELECT {_QUALIFIED}, 1 - (chunks.embedding <=> %s::vector) AS score FROM chunks "
        f"WHERE {where} ORDER BY chunks.embedding <=> %s::vector LIMIT %s"
    )

    exact_sql = sql.replace(
        "ORDER BY chunks.embedding <=> %s::vector", "ORDER BY (chunks.embedding <=> %s::vector) + 0"
    )  # same query; the `+ 0` keeps the HNSW index out, giving an exact scan of allowed rows

    def work(conn: psycopg.Connection):
        # HNSW finds neighbours first and the filter removes some afterwards, so a restricted
        # user could get < k rows. Iterative scans (pgvector >= 0.8) keep scanning until k rows
        # pass the filter; otherwise a larger ef_search is the fallback.
        if db.supports_iterative_scan(conn):
            conn.execute("SELECT set_config('hnsw.iterative_scan', 'strict_order', true)")
            conn.execute(
                "SELECT set_config('hnsw.max_scan_tuples', %s, true)", (str(HNSW_MAX_SCAN_TUPLES),)
            )
        conn.execute(
            "SELECT set_config('hnsw.ef_search', %s, true)", (str(min(1000, max(100, 4 * k))),)
        )
        args = [Vector(vec), *params, Vector(vec), k]
        rows = conn.execute(sql, args).fetchall()
        if len(rows) >= k:
            return rows
        # HNSW is approximate: some nodes are unreachable in the graph, so the index can still
        # return fewer than k although more allowed rows exist. Complete the list with an exact
        # scan over the (already permission-filtered) rows, within the remaining deadline.
        remaining = int(ctx.deadline_ms - (time.perf_counter() - started) * 1000)
        if remaining < 1:
            return rows
        try:
            with conn.transaction():
                conn.execute("SELECT set_config('statement_timeout', %s, true)", (str(remaining),))
                exact = conn.execute(exact_sql, args).fetchall()
        except psycopg.errors.QueryCanceled:
            return rows  # out of time: keep what the index found rather than fail the search
        return exact if len(exact) > len(rows) else rows

    rows = _run(ctx, work)
    kept, dropped = _verified(ctx, version, f.include_superseded, rows)
    ranked = [(r, float(r[_NCOLS])) for r in kept]
    _audit(ctx, "vector", f, [r[0] for r in kept], dropped)
    return _response(ctx, SearchType.VECTOR, version, ranked, started)


def _check_vector(vec: Sequence[float], given_version: str | None, active: str) -> list[float]:
    if given_version is not None and given_version != active:
        raise _error(
            ErrorCode.B_EMBEDDING_VERSION_MISMATCH,
            f"query vector was made with {given_version!r}, index serves {active!r}",
        )
    try:
        out = [float(x) for x in vec]
    except (TypeError, ValueError):
        raise _error(
            ErrorCode.B_INVALID_REQUEST, "query_vector must be a list of numbers"
        ) from None
    if len(out) != DIMENSION:
        raise _error(
            ErrorCode.B_EMBEDDING_VERSION_MISMATCH,
            f"query vector has {len(out)} dimensions, index serves {DIMENSION} ({active})",
        )
    if not all(math.isfinite(x) for x in out):
        raise _error(ErrorCode.B_INVALID_REQUEST, "query_vector contains NaN or infinity")
    return out


def keyword_search(
    ctx: SearchContext,
    query_text: str,
    k: int = 30,
    filters: SearchFilters | Mapping[str, Any] | None = None,
) -> SearchResponse:
    """BM25 over context_header + text (ParadeDB pg_search), best first. A chunk matches when it
    contains any query token; the BM25 score ranks them. The query is matched as plain tokens,
    never parsed as query syntax."""
    ctx = _require_context(ctx)
    f, k = _parse_filters(filters), _check_k(k)
    if not isinstance(query_text, str) or not query_text.strip():
        raise _error(ErrorCode.B_INVALID_REQUEST, "query_text must be a non-empty string")
    version = active_embedding_version()
    started = time.perf_counter()
    where, params = _where(ctx, version, f)
    sql = (
        f"SELECT {_QUALIFIED}, pdb.score(chunks.chunk_id) AS score FROM chunks "
        f"WHERE (chunks.context_header ||| %s::text OR chunks.text ||| %s::text) AND {where} "
        "ORDER BY score DESC, chunks.chunk_id LIMIT %s"
    )
    rows = _run(
        ctx,
        lambda conn: conn.execute(sql, [query_text, query_text, *params, k]).fetchall(),
    )
    kept, dropped = _verified(ctx, version, f.include_superseded, rows)
    ranked = [(r, float(r[_NCOLS])) for r in kept]
    _audit(ctx, "keyword", f, [r[0] for r in kept], dropped)
    return _response(ctx, SearchType.KEYWORD, version, ranked, started)


# --- lookups --------------------------------------------------------------------------------


def _fetch_visible(
    ctx: SearchContext, conn: psycopg.Connection, extra_sql: str, extra: list, include_superseded
) -> list[tuple]:
    version = active_embedding_version()
    perm, perm_params = _permission_sql(ctx, version, include_superseded)
    sql = f"SELECT {_QUALIFIED} FROM chunks WHERE {perm} AND {extra_sql}"
    return conn.execute(sql, [*perm_params, *extra]).fetchall()


def get_chunks(
    ctx: SearchContext, chunk_ids: Sequence[str], *, include_superseded: bool = False
) -> list[ChunkRecord]:
    """Chunks the caller may read, in the order requested. Unknown and forbidden ids are both
    silently absent (the caller cannot tell them apart)."""
    ctx = _require_context(ctx)
    ids = _check_ids(chunk_ids)
    version = active_embedding_version()
    rows = _run(
        ctx,
        lambda conn: _fetch_visible(
            ctx, conn, "chunks.chunk_id = ANY(%s)", [ids], include_superseded
        ),
    )
    kept, dropped = _verified(ctx, version, include_superseded, rows)
    by_id = {r[0]: r for r in kept}
    _audit(
        ctx,
        "get_chunks",
        SearchFilters(include_superseded=include_superseded),
        list(by_id),
        dropped,
    )
    return [_record(by_id[i]) for i in ids if i in by_id]


def _check_ids(chunk_ids: Sequence[str]) -> list[str]:
    if (
        isinstance(chunk_ids, str)
        or not isinstance(chunk_ids, Sequence)
        or not all(isinstance(i, str) for i in chunk_ids)
        or len(chunk_ids) > MAX_IDS
    ):
        raise _error(ErrorCode.B_INVALID_REQUEST, f"chunk_ids must be up to {MAX_IDS} strings")
    return list(dict.fromkeys(chunk_ids))


def get_parent(
    ctx: SearchContext, chunk_id: str, *, include_superseded: bool = False
) -> ParentChunk | None:
    """The parent (section) text of a chunk. Visible only if the child chunk is visible to the
    caller: the parent has no ACL of its own, it inherits the child's. None if not visible."""
    ctx = _require_context(ctx)
    if not isinstance(chunk_id, str) or not chunk_id:
        raise _error(ErrorCode.B_INVALID_REQUEST, "chunk_id must be a non-empty string")
    version = active_embedding_version()

    def work(conn: psycopg.Connection):
        perm, params = _permission_sql(ctx, version, include_superseded)
        sql = (
            f"SELECT {_QUALIFIED}, p.parent_id, p.document_id, p.document_version, p.tenant_id, "
            "p.text, p.section_path, p.page_start, p.page_end FROM chunks "
            "JOIN parent_chunks p ON p.parent_id = chunks.parent_id "
            f"WHERE chunks.chunk_id = %s AND p.tenant_id = chunks.tenant_id AND {perm}"
        )
        return conn.execute(sql, [chunk_id, *params]).fetchall()

    rows = _run(ctx, work)
    kept, dropped = _verified(ctx, version, include_superseded, rows)
    _audit(
        ctx,
        "get_parent",
        SearchFilters(include_superseded=include_superseded),
        [r[0] for r in kept],
        dropped,
    )
    for row in kept:
        pid, doc, ver, tenant, text, path, p0, p1 = row[_NCOLS:]
        if tenant != ctx.tenant_id:  # the parent row must belong to the caller's tenant too
            security_log.error(
                "SECURITY ALERT: parent tenant mismatch request_id=%s parent_id=%s",
                ctx.request_id,
                pid,
            )
            continue
        return ParentChunk(
            parent_id=pid, document_id=doc, document_version=ver, text=text,
            section_path=path, page_start=p0, page_end=p1,
        )  # fmt: skip
    return None


def get_neighbors(
    ctx: SearchContext,
    chunk_id: str,
    before: int = 1,
    after: int = 1,
    *,
    include_superseded: bool = False,
) -> list[ChunkRecord]:
    """Chunks next to `chunk_id` in the same section of the same document version, by ordinal
    (`before` earlier, `after` later; the chunk itself is not included), in reading order.
    Same permission filter as search; [] if the anchor is not visible."""
    ctx = _require_context(ctx)
    if not isinstance(chunk_id, str) or not chunk_id:
        raise _error(ErrorCode.B_INVALID_REQUEST, "chunk_id must be a non-empty string")
    for n in (before, after):
        if isinstance(n, bool) or not isinstance(n, int) or not 0 <= n <= MAX_NEIGHBORS:
            raise _error(
                ErrorCode.B_INVALID_REQUEST, f"before/after must be integers 0..{MAX_NEIGHBORS}"
            )
    version = active_embedding_version()

    def work(conn: psycopg.Connection):
        perm, params = _permission_sql(ctx, version, include_superseded)
        sql = (
            f"SELECT {_QUALIFIED} FROM chunks JOIN chunks a ON a.chunk_id = %s "
            "AND a.document_id = chunks.document_id "
            "AND a.document_version = chunks.document_version "
            "AND a.section_path = chunks.section_path AND a.tenant_id = chunks.tenant_id "
            "AND a.access_control && %s::text[] "
            "AND chunks.chunk_id <> a.chunk_id "
            "AND chunks.ordinal BETWEEN a.ordinal - %s AND a.ordinal + %s "
            f"WHERE {perm} ORDER BY chunks.ordinal"
        )
        return conn.execute(
            sql, [chunk_id, list(ctx.principals), before, after, *params]
        ).fetchall()

    rows = _run(ctx, work)
    kept, dropped = _verified(ctx, version, include_superseded, rows)
    _audit(
        ctx,
        "get_neighbors",
        SearchFilters(include_superseded=include_superseded),
        [r[0] for r in kept],
        dropped,
    )
    return [_record(r) for r in kept]


# --- health ---------------------------------------------------------------------------------

EXPECTED_INDEXES = (
    "chunks_embedding_hnsw",
    "chunks_bm25",
    "chunks_access_control_gin",
    "chunks_tenant_status_latest",
)


def health() -> HealthStatus:
    """Active embedding version, chunk counts by status, and index status. Never raises: a
    database that cannot be reached is reported as status "down"."""
    version = active_embedding_version()
    try:
        with db.connect() as conn, conn.transaction():
            conn.execute("SELECT set_config('statement_timeout', '5000', true)")
            counts = dict(conn.execute("SELECT status, count(*) FROM chunks GROUP BY status"))
            stale = conn.execute(
                "SELECT count(*) FROM chunks WHERE embedding_version <> %s", (version,)
            ).fetchone()[0]
            present = {
                name: ok
                for name, ok in conn.execute(
                    "SELECT c.relname, i.indisvalid AND i.indisready FROM pg_index i "
                    "JOIN pg_class c ON c.oid = i.indexrelid WHERE c.relname = ANY(%s)",
                    (list(EXPECTED_INDEXES),),
                )
            }
    except psycopg.Error as exc:
        return HealthStatus(
            status="down",
            embedding_version=version,
            counts_by_status={},
            stale_embedding_chunks=0,
            indexes={n: "missing" for n in EXPECTED_INDEXES},
            problems=[f"database unavailable: {type(exc).__name__}"],
        )
    indexes = {
        n: ("missing" if n not in present else "valid" if present[n] else "invalid")
        for n in EXPECTED_INDEXES
    }
    problems = [f"index {n} is {s}" for n, s in indexes.items() if s != "valid"]
    if stale:
        problems.append(f"{stale} chunks have a different embedding_version than {version}")
    return HealthStatus(
        status="ok" if not problems else "degraded",
        embedding_version=version,
        counts_by_status={str(k): int(v) for k, v in counts.items()},
        stale_embedding_chunks=int(stale),
        indexes=indexes,
        problems=problems,
    )
