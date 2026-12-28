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
- ctx.deadline_ms covers the whole call: what is left is recomputed before every database query
  and before the answer is returned. Past it the caller gets B_TIMEOUT, never a late result.
- No read runs until the database passes the readiness check (facade/readiness.py).
- Every error leaves as a BException with request_id, index_version and took_ms. An unexpected
  exception is replaced by a safe one naming only its class.
- Every call: an OpenTelemetry span, one JSON log line (no chunk or query text), and a row in
  `search_audit` (the only place query text is stored).
"""

import hashlib
import logging
import math
import re
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, TypeVar

import psycopg
from pgvector import Vector
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from component_b import telemetry
from component_b.chunker.origin import exact_digest
from component_b.contracts import (
    BM25_INDEX_VERSION,
    MAX_LOOKUP_CHUNKS,
    MAX_LOOKUP_ITEMS,
    PRINCIPAL_PATTERN,
    BError,
    ChunkOrigin,
    ChunkRecord,
    DocumentState,
    ErrorCode,
    HealthStatus,
    LookupChunk,
    LookupItem,
    ParentChunk,
    QueryEmbedding,
    Readiness,
    RevisionLookupResponse,
    RevisionRef,
    SearchContext,
    SearchFilters,
    SearchResponse,
    SearchResult,
    SearchType,
)
from component_b.embedder import embed_query as _embed_query
from component_b.errors import BException

from . import db, readiness
from .active import ActiveEmbedding, default_active, load_active

STAGE = "M6_facade"
MAX_IDS = 200
MAX_NEIGHBORS = 20
HNSW_MAX_SCAN_TUPLES = 100_000
AUDIT_TIMEOUT_MS = 2000  # the audit write is kept even after the deadline, but never hangs

security_log = logging.getLogger("component_b.security")
audit_log = logging.getLogger("component_b.audit")

T = TypeVar("T")
_PRINCIPAL = re.compile(PRINCIPAL_PATTERN)

__all__ = [
    "active_embedding_version",
    "check_ready",
    "embed_query",
    "embed_query_versioned",
    "get_chunks",
    "get_neighbors",
    "get_origins",
    "get_parent",
    "health",
    "keyword_search",
    "lookup_by_revision",
    "vector_search",
    "vector_search_text",
]

_BASE_COLUMNS = [
    "chunk_id", "parent_id", "document_id", "document_version", "tenant_id", "text",
    "context_header", "chunk_type", "section_path", "page_start", "page_end", "locator",
    "char_start", "char_end", "ordinal", "token_count", "text_hash", "metadata",
    "access_control", "acl_version", "status", "is_latest", "embedding_version",
    "chunker_version", "generation_id",
]  # fmt: skip
_NCOLS = len(_BASE_COLUMNS)


def _select_columns(active: ActiveEmbedding) -> str:
    """The chunk columns; `embedding_version` is the version that served the row."""
    cols = []
    for c in _BASE_COLUMNS:
        if c == "embedding_version":
            cols.append(f"chunks.{active.version_column} AS embedding_version")
        else:
            cols.append(f"chunks.{c}")
    return ", ".join(cols)


# --- observability ---------------------------------------------------------------------------


@dataclass
class _Obs:
    op: str
    k: int | None = None
    query_text: str | None = None
    filters: dict = field(default_factory=dict)
    returned: int = 0
    acl_dropped: int = 0
    ids: list[str] = field(default_factory=list)
    embedding_version: str | None = None
    started: float = 0.0
    deadline_ms: int | None = None

    def took_ms(self) -> int:
        return int((time.perf_counter() - self.started) * 1000)

    def remaining_ms(self) -> int:
        """What is left of ctx.deadline_ms; raises B_TIMEOUT when nothing is."""
        left = int(self.deadline_ms - (time.perf_counter() - self.started) * 1000)
        if left < 1:
            raise self.timeout()
        return left

    def expired(self) -> bool:
        return (
            self.deadline_ms is not None
            and (time.perf_counter() - self.started) * 1000 > self.deadline_ms
        )

    def timeout(self) -> BException:
        return _error(
            ErrorCode.B_TIMEOUT, f"deadline of {self.deadline_ms} ms passed", retryable=True
        )


def _index_version(embedding_version: str | None, generation_ids: Sequence[str] = ()) -> str:
    """'<embedding_version>|<BM25 index version>|gen:<digest of the generations that answered>'.
    The digest covers only generations of rows the caller was given."""
    ids = sorted(set(generation_ids))
    gen = hashlib.sha256("\n".join(ids).encode()).hexdigest()[:16] if ids else "none"
    return f"{embedding_version or 'unknown'}|{BM25_INDEX_VERSION}|gen:{gen}"


@contextmanager
def _observed(
    op: str, ctx: object, *, k: object = None, query_text: str | None = None
) -> Iterator[_Obs]:
    """Span + one JSON log line + audit row around a facade call. Logs never carry query or
    chunk text; `search_audit.query_text` is the only place the query text is kept."""
    request_id = getattr(ctx, "request_id", None)
    tenant_id = getattr(ctx, "tenant_id", None)
    obs = _Obs(op, k if isinstance(k, int) and not isinstance(k, bool) else None, query_text)
    obs.started = time.perf_counter()
    deadline = getattr(ctx, "deadline_ms", None)
    obs.deadline_ms = deadline if type(deadline) is int and deadline > 0 else None
    echo = request_id if isinstance(request_id, str) and request_id else "unknown"
    status, error_code = "ok", None
    with telemetry.span(
        f"b.facade.{op}", request_id=request_id, tenant_id=tenant_id, k=obs.k
    ) as sp:
        trace_id = getattr(ctx, "trace_id", None) or telemetry.current_trace_id()
        if trace_id:
            sp.set_attribute("b.trace_id", trace_id)
        try:
            try:
                yield obs
                if obs.expired():  # the answer is ready, but too late to be used
                    raise obs.timeout()
            except BException:
                raise
            except Exception as exc:
                # its text could hold row data or connection details: keep the class only
                audit_log.error("unexpected error op=%s: %s", op, type(exc).__name__)
                raise _error(
                    ErrorCode.B_BACKEND_UNAVAILABLE, f"internal error: {type(exc).__name__}"
                ) from None
        except BException as exc:
            status, error_code = "error", str(exc.error_code)
            obs.ids, obs.returned = [], 0  # nothing was handed out
            exc.error = exc.error.model_copy(
                update={
                    "request_id": exc.error.request_id or echo,
                    "index_version": _index_version(obs.embedding_version),
                    "took_ms": obs.took_ms(),
                }
            )
            raise
        finally:
            took_ms = obs.took_ms()
            sp.set_attribute("b.returned", obs.returned)
            sp.set_attribute("b.acl_dropped", obs.acl_dropped)
            sp.set_attribute("b.status", status)
            telemetry.log_call(
                op,
                request_id=request_id,
                trace_id=trace_id,
                tenant_id=tenant_id,
                k=obs.k,
                returned=obs.returned,
                acl_dropped=obs.acl_dropped,
                embedding_version=obs.embedding_version,
                took_ms=took_ms,
                status=status,
                **({"error_code": error_code} if error_code else {}),
            )
            if isinstance(ctx, SearchContext) and request_id and tenant_id:
                _write_audit(ctx, obs, trace_id, status, error_code)


def _write_audit(ctx: SearchContext, obs: _Obs, trace_id, status, error_code) -> None:
    """Best effort: a failing audit write is logged loudly but never blocks or fails a read."""
    try:
        with db.connect_audit() as conn:
            conn.execute(f"SET statement_timeout = {AUDIT_TIMEOUT_MS}")
            conn.execute(
                "INSERT INTO search_audit (request_id, trace_id, tenant_id, principals, op, "
                "query_text, filters, k, returned_chunk_ids, acl_dropped, embedding_version, "
                "status, error_code) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    ctx.request_id, trace_id, ctx.tenant_id, list(ctx.principals), obs.op,
                    obs.query_text, Jsonb(obs.filters), obs.k, obs.ids, obs.acl_dropped,
                    obs.embedding_version, status, error_code,
                ),
            )  # fmt: skip
    except Exception as exc:  # noqa: BLE001
        audit_log.error(
            "AUDIT WRITE FAILED request_id=%s op=%s: %s", ctx.request_id, obs.op, type(exc).__name__
        )


# --- request checks -------------------------------------------------------------------------


def _error(code: ErrorCode, message: str, *, retryable: bool = False) -> BException:
    return BException(BError(error_code=code, message=message, retryable=retryable, stage=STAGE))


def _require_context(ctx: object) -> SearchContext:
    """Reject anything that is not a complete, trusted SearchContext before any query runs."""
    if not isinstance(ctx, SearchContext):
        raise _error(ErrorCode.B_CONTEXT_REQUIRED, "a SearchContext is required")
    if not ctx.tenant_id or not ctx.tenant_id.strip():
        raise _error(ErrorCode.B_CONTEXT_REQUIRED, "ctx.tenant_id is required")
    deadline = ctx.deadline_ms
    if not ctx.request_id or type(deadline) is not int or deadline <= 0:
        raise _error(ErrorCode.B_CONTEXT_REQUIRED, "ctx.request_id and ctx.deadline_ms required")
    # never repaired: a guessed prefix could grant access the gateway did not mean to give
    principals = ctx.principals
    if (
        not isinstance(principals, list)
        or not principals
        or not all(isinstance(p, str) and _PRINCIPAL.fullmatch(p) for p in principals)
    ):
        raise _error(
            ErrorCode.B_INVALID_REQUEST,
            "ctx.principals must be a non-empty list of canonical principals "
            "('group:<name>', 'user:<name>' or 'role:<name>')",
        )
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
    ctx: SearchContext, active: ActiveEmbedding, include_superseded: bool
) -> tuple[str, list[Any]]:
    """tenant AND ACL overlap AND status AND latest AND embedding version.

    `include_superseded` only adds SUPERSEDED (older, kept) versions of documents the caller may
    already read. It never touches the tenant or ACL conditions.
    """
    sql = (
        "chunks.tenant_id = %s AND chunks.access_control && %s::text[] "
        "AND (chunks.status = 'ACTIVE' OR (chunks.status = 'SUPERSEDED' AND %s)) "
        f"AND (chunks.is_latest OR %s) AND chunks.{active.version_column} = %s"
    )
    return sql, [
        ctx.tenant_id,
        list(ctx.principals),
        include_superseded,
        include_superseded,
        active.version,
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


def _where(ctx: SearchContext, active: ActiveEmbedding, f: SearchFilters) -> tuple[str, list[Any]]:
    perm, perm_params = _permission_sql(ctx, active, f.include_superseded)
    extra, extra_params = _filter_sql(f)
    return perm + extra, perm_params + extra_params


# --- execution ------------------------------------------------------------------------------


class _Deadlined:
    """A connection whose every query gets statement_timeout = what is left of the deadline."""

    def __init__(self, conn: psycopg.Connection, obs: _Obs) -> None:
        self._conn, self._obs = conn, obs

    def execute(self, query: str, params: Sequence[Any] | None = None):
        left = self._obs.remaining_ms()
        self._conn.execute("SELECT set_config('statement_timeout', %s, true)", (str(left),))
        return self._conn.execute(query, params)


def _run(
    work: Callable[[_Deadlined, ActiveEmbedding], T],
    obs: _Obs,
    *,
    refresh: bool = False,
) -> tuple[T, ActiveEmbedding]:
    """One read-only transaction within the deadline. The active embedding is read ONCE and the
    whole call uses that reading; `refresh` reads it from the database, not the per-process
    cache. Returns the work result and that embedding."""
    try:
        _require_ready(obs)
        with db.connect(connect_timeout=_connect_seconds(obs)) as conn, conn.transaction():
            timed = _Deadlined(conn, obs)
            active = load_active(timed, refresh=refresh)
            obs.embedding_version = active.version
            return work(timed, active), active
    except psycopg.errors.QueryCanceled:
        raise obs.timeout() from None
    except psycopg.OperationalError as exc:
        if obs.expired():
            raise obs.timeout() from None
        # the driver's text can name hosts and users: log its class, return neither
        audit_log.error("database unavailable: %s", type(exc).__name__)
        raise _error(
            ErrorCode.B_BACKEND_UNAVAILABLE, "database unavailable", retryable=True
        ) from None
    except psycopg.Error as exc:
        raise _error(
            ErrorCode.B_BACKEND_UNAVAILABLE, f"database error: {type(exc).__name__}", retryable=True
        ) from None
    except ValueError:  # bad index_config row
        raise _error(ErrorCode.B_BACKEND_UNAVAILABLE, "invalid index configuration") from None


def _connect_seconds(obs: _Obs) -> int:
    return min(max(2, math.ceil(obs.remaining_ms() / 1000)), 10)  # libpq's minimum is 2 s


def _require_ready(obs: _Obs) -> None:
    """Refuse to read from a database that has not passed the readiness check."""
    settings = db.settings()
    if readiness.passed(settings):
        return
    with db.connect(_connect_seconds(obs), vector=False) as conn, conn.transaction():
        reasons = readiness.check(_Deadlined(conn, obs))
    if reasons:
        security_log.error("facade not ready: %s", "; ".join(reasons))
        raise _error(
            ErrorCode.B_BACKEND_UNAVAILABLE,
            f"facade not ready: {'; '.join(reasons)}",
            retryable=True,
        )
    readiness.remember(settings)


def check_ready() -> Readiness:
    """Check the database now: required extensions, every migration applied, a usable active
    embedding, and the facade role's grants. Call it at startup. Never raises."""
    try:
        with db.connect(vector=False) as conn, conn.transaction():
            conn.execute("SELECT set_config('statement_timeout', '5000', true)")
            reasons = readiness.check(conn)
    except psycopg.Error as exc:
        reasons = [f"database unavailable: {type(exc).__name__}"]
    readiness.remember(None if reasons else db.settings())
    return Readiness(ready=not reasons, reasons=reasons)


def _verified(
    ctx: SearchContext,
    active: ActiveEmbedding,
    include_superseded: bool,
    rows: Sequence[tuple],
    obs: _Obs,
):
    """Second line of defence: re-check tenant, ACL, status, latest and embedding version in
    Python. A row that fails is dropped and raised as a security alert (it should never happen).
    The dropped count goes to the log and audit row, never to the caller."""
    principals = set(ctx.principals)
    kept = []
    for row in rows:
        r = dict(zip(_BASE_COLUMNS, row[:_NCOLS], strict=True))
        allowed_status = r["status"] == "ACTIVE" or (
            include_superseded and r["status"] == "SUPERSEDED"
        )
        ok = (
            r["tenant_id"] == ctx.tenant_id
            and bool(principals & set(r["access_control"] or []))
            and allowed_status
            and (r["is_latest"] or include_superseded)
            and r["embedding_version"] == active.version
        )
        if ok:
            kept.append(row)
        else:
            obs.acl_dropped += 1
            security_log.error(
                "SECURITY ALERT: row failed the facade re-check and was dropped "
                "request_id=%s tenant=%s chunk_id=%s row_tenant=%s",
                ctx.request_id,
                ctx.tenant_id,
                r["chunk_id"],
                r["tenant_id"],
            )
    return kept


_RECORD_FIELDS = (
    "chunk_id", "parent_id", "document_id", "document_version", "tenant_id", "text",
    "context_header", "chunk_type", "section_path", "page_start", "page_end", "locator",
    "char_start", "char_end", "ordinal", "token_count", "text_hash", "metadata",
    "chunker_version", "is_latest", "embedding_version", "generation_id",
)  # fmt: skip


def _record(row: tuple) -> ChunkRecord:
    r = dict(zip(_BASE_COLUMNS, row[:_NCOLS], strict=True))
    try:
        return ChunkRecord.model_validate(
            {**{k: r[k] for k in _RECORD_FIELDS}, "status": DocumentState(r["status"])}
        )
    except ValidationError:
        raise _error(
            ErrorCode.B_BACKEND_UNAVAILABLE,
            f"stored chunk {r['chunk_id']} does not match the contract",
        ) from None


def _finish(obs: _Obs, kept: Sequence[tuple], filters: SearchFilters) -> None:
    obs.ids = [r[0] for r in kept]
    obs.returned = len(kept)
    obs.filters = filters.model_dump(mode="json")
    audit_log.info(
        "search op=%s returned=%s dropped_by_recheck=%s", obs.op, obs.returned, obs.acl_dropped
    )


def _response(ctx, kind, active, ranked, obs: _Obs) -> SearchResponse:
    results = [
        SearchResult(rank=i, score=score, chunk=_record(row))
        for i, (row, score) in enumerate(ranked, start=1)
    ]
    return SearchResponse(
        request_id=ctx.request_id,
        search_type=kind,
        index_version=_index_version(active.version, [r.chunk.generation_id for r in results]),
        embedding_version=active.version,
        results=results,
        returned=len(results),
        filtered_out_by_acl=None,  # never revealed to the caller; see the audit log
        took_ms=obs.took_ms(),
        status="ok",
    )


def _require_index_ready(conn: psycopg.Connection, active: ActiveEmbedding) -> None:
    """Edge case: database reachable but the HNSW index is missing or still building. Vector
    search says so (retryable) instead of silently scanning the whole table; keyword search is
    unaffected."""
    row = conn.execute(
        "SELECT i.indisvalid AND i.indisready FROM pg_index i WHERE i.indexrelid = to_regclass(%s)",
        (active.index_name,),
    ).fetchone()
    if row is None or not row[0]:
        raise _error(
            ErrorCode.B_BACKEND_UNAVAILABLE,
            f"vector index {active.index_name} is not ready; keyword search still works",
            retryable=True,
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

    `embedding_version` is the version the vector was made with (from `embed_query_versioned`).
    If it is given and no longer active, or the dimension differs, the call fails with
    B_EMBEDDING_VERSION_MISMATCH, retryable: embed again. Without it, a switch to a model of the
    same dimension cannot be detected, so always pass it (or use `vector_search_text`).
    """
    with _observed("vector_search", ctx, k=k) as obs:
        ctx = _require_context(ctx)
        f, k = _parse_filters(filters), _check_k(k)
        vec = _check_numbers(query_vector)
        if embedding_version is not None and not isinstance(embedding_version, str):
            raise _error(ErrorCode.B_INVALID_REQUEST, "embedding_version must be a string")

        def vector_for(active: ActiveEmbedding) -> list[float]:
            _check_version(vec, embedding_version, active)
            return vec

        # a caller's version is compared with the database, not with a cache that may be stale
        refresh = embedding_version is not None
        return _nearest(ctx, obs, vector_for, k, f, refresh=refresh)


def vector_search_text(
    ctx: SearchContext,
    query_text: str,
    k: int = 30,
    filters: SearchFilters | Mapping[str, Any] | None = None,
    *,
    model=None,
) -> SearchResponse:
    """vector_search from text. The active version is read once; the query is embedded with that
    model and searched against that model's vectors, so a switch in between cannot cause a
    mismatch. `model` replaces the loaded model in tests."""
    text = query_text if isinstance(query_text, str) else None
    with _observed("vector_search_text", ctx, k=k, query_text=text) as obs:
        ctx = _require_context(ctx)
        f, k = _parse_filters(filters), _check_k(k)
        _check_text(text)

        def vector_for(active: ActiveEmbedding) -> list[float]:
            return _embed_for(active, text, model)

        return _nearest(ctx, obs, vector_for, k, f, refresh=True)


def _nearest(
    ctx: SearchContext,
    obs: _Obs,
    vector_for: Callable[[ActiveEmbedding], list[float]],
    k: int,
    f: SearchFilters,
    *,
    refresh: bool,
) -> SearchResponse:
    def work(conn: _Deadlined, active: ActiveEmbedding):
        vec = vector_for(active)
        _require_index_ready(conn, active)
        where, params = _where(ctx, active, f)
        col = active.column  # "embedding" | "embedding_next": from a closed set
        order = f"chunks.{col} <=> %s::vector"
        sql = (
            f"SELECT {_select_columns(active)}, 1 - (chunks.{col} <=> %s::vector) AS score "
            f"FROM chunks WHERE {where} ORDER BY {order} LIMIT %s"
        )
        # Same query; the `+ 0` keeps the HNSW index out: an exact scan of allowed rows.
        exact_sql = sql.replace(f"ORDER BY {order}", f"ORDER BY ({order}) + 0")

        # HNSW finds neighbours first and the filter removes some afterwards, so a
        # restricted user could get < k rows. Iterative scans (pgvector >= 0.8) keep
        # scanning until k rows pass the filter; otherwise a larger ef_search is the fallback.
        if db.supports_iterative_scan(conn):
            conn.execute("SELECT set_config('hnsw.iterative_scan', 'strict_order', true)")
            conn.execute(
                "SELECT set_config('hnsw.max_scan_tuples', %s, true)",
                (str(HNSW_MAX_SCAN_TUPLES),),
            )
        conn.execute(
            "SELECT set_config('hnsw.ef_search', %s, true)", (str(min(1000, max(100, 4 * k))),)
        )
        args = [Vector(vec), *params, Vector(vec), k]
        rows = conn.execute(sql, args).fetchall()
        if len(rows) >= k:
            return rows
        # HNSW is approximate: some nodes are unreachable in the graph, so the index can
        # still return fewer than k although more allowed rows exist. Complete the list
        # with an exact scan over the (already permission-filtered) rows.
        exact = conn.execute(exact_sql, args).fetchall()
        return exact if len(exact) > len(rows) else rows

    rows, active = _run(work, obs, refresh=refresh)
    kept = _verified(ctx, active, f.include_superseded, rows, obs)
    _finish(obs, kept, f)
    ranked = [(r, float(r[_NCOLS])) for r in kept]
    return _response(ctx, SearchType.VECTOR, active, ranked, obs)


def _check_numbers(vec: Sequence[float]) -> list[float]:
    try:
        out = [float(x) for x in vec]
    except (TypeError, ValueError):
        raise _error(
            ErrorCode.B_INVALID_REQUEST, "query_vector must be a list of numbers"
        ) from None
    if not all(math.isfinite(x) for x in out):
        raise _error(ErrorCode.B_INVALID_REQUEST, "query_vector contains NaN or infinity")
    return out


def _check_version(vec: list[float], given_version: str | None, active: ActiveEmbedding) -> None:
    if given_version is not None and given_version != active.version:
        raise _error(
            ErrorCode.B_EMBEDDING_VERSION_MISMATCH,
            f"query vector was made with {given_version!r}, index serves {active.version!r}: "
            "embed the query again",
            retryable=True,
        )
    if len(vec) != active.dim:
        raise _error(
            ErrorCode.B_EMBEDDING_VERSION_MISMATCH,
            f"query vector has {len(vec)} dimensions, index serves {active.dim} "
            f"({active.version}): embed the query again",
            retryable=True,
        )


def _check_text(text: str | None) -> None:
    if text is None or not text.strip():
        raise _error(ErrorCode.B_INVALID_REQUEST, "query_text must be a non-empty string")


def keyword_search(
    ctx: SearchContext,
    query_text: str,
    k: int = 30,
    filters: SearchFilters | Mapping[str, Any] | None = None,
) -> SearchResponse:
    """BM25 over context_header + text (ParadeDB pg_search), best first. A chunk matches when it
    contains any query token; the BM25 score ranks them. The query is matched as plain tokens,
    never parsed as query syntax."""
    text = query_text if isinstance(query_text, str) else None
    with _observed("keyword_search", ctx, k=k, query_text=text) as obs:
        ctx = _require_context(ctx)
        f, k = _parse_filters(filters), _check_k(k)
        _check_text(text)

        def work(conn: _Deadlined, active: ActiveEmbedding):
            where, params = _where(ctx, active, f)
            sql = (
                f"SELECT {_select_columns(active)}, pdb.score(chunks.chunk_id) AS score "
                "FROM chunks "
                "WHERE (chunks.context_header ||| %s::text OR chunks.text ||| %s::text) "
                f"AND {where} ORDER BY score DESC, chunks.chunk_id LIMIT %s"
            )
            return conn.execute(sql, [text, text, *params, k]).fetchall()

        rows, active = _run(work, obs)
        kept = _verified(ctx, active, f.include_superseded, rows, obs)
        _finish(obs, kept, f)
        ranked = [(r, float(r[_NCOLS])) for r in kept]
        return _response(ctx, SearchType.KEYWORD, active, ranked, obs)


# --- lookups --------------------------------------------------------------------------------


def get_chunks(
    ctx: SearchContext, chunk_ids: Sequence[str], *, include_superseded: bool = False
) -> list[ChunkRecord]:
    """Chunks the caller may read, in the order requested. Unknown and forbidden ids are both
    silently absent (the caller cannot tell them apart)."""
    with _observed("get_chunks", ctx) as obs:
        ctx = _require_context(ctx)
        ids = _check_ids(chunk_ids)

        def work(conn: _Deadlined, active: ActiveEmbedding):
            perm, params = _permission_sql(ctx, active, include_superseded)
            sql = (
                f"SELECT {_select_columns(active)} FROM chunks "
                f"WHERE {perm} AND chunks.chunk_id = ANY(%s)"
            )
            return conn.execute(sql, [*params, ids]).fetchall()

        rows, active = _run(work, obs)
        kept = _verified(ctx, active, include_superseded, rows, obs)
        _finish(obs, kept, SearchFilters(include_superseded=include_superseded))
        by_id = {r[0]: r for r in kept}
        return [_record(by_id[i]) for i in ids if i in by_id]


def get_origins(
    ctx: SearchContext, chunk_ids: Sequence[str], *, include_superseded: bool = False
) -> list[ChunkOrigin]:
    """Source maps of the chunks the caller may read, in the order requested, under the same
    permission filter as get_chunks. Unknown ids, forbidden ids and chunks without a map
    (indexed before migration 009) are all silently absent: treat them as unsupported."""
    with _observed("get_origins", ctx) as obs:
        ctx = _require_context(ctx)
        ids = _check_ids(chunk_ids)

        def work(conn: _Deadlined, active: ActiveEmbedding):
            perm, params = _permission_sql(ctx, active, include_superseded)
            sql = (
                f"SELECT {_select_columns(active)}, o.origin FROM chunks "
                "JOIN chunk_origins o ON o.chunk_id = chunks.chunk_id "
                f"WHERE {perm} AND chunks.chunk_id = ANY(%s)"
            )
            return conn.execute(sql, [*params, ids]).fetchall()

        rows, active = _run(work, obs)
        by_id: dict[str, ChunkOrigin] = {}
        kept = _verified(ctx, active, include_superseded, rows, obs)
        _finish(obs, kept, SearchFilters(include_superseded=include_superseded))
        for row in kept:
            record = _record(row)
            origin = _checked_origin(ctx, record, row[_NCOLS])
            if origin is None:
                continue
            by_id[record.chunk_id] = origin
        obs.ids = [i for i in ids if i in by_id]
        obs.returned = len(by_id)
        return [by_id[i] for i in obs.ids]


def _checked_origin(ctx: SearchContext, record: ChunkRecord, stored: object) -> ChunkOrigin | None:
    """The stored source map, or None (logged) when it does not belong to the chunk as stored."""
    try:
        origin = ChunkOrigin.model_validate(stored)
    except ValidationError:
        origin = None
    if (
        origin is None
        or origin.chunk_id != record.chunk_id
        or origin.generation_id != record.generation_id
        or origin.exact_digest != exact_digest(record.text)
    ):
        audit_log.error(
            "source map does not match the stored chunk request_id=%s chunk_id=%s",
            ctx.request_id,
            record.chunk_id,
        )
        return None
    return origin


# --- registry lookup (platform adapter) -------------------------------------------------------


def _check_items(items: object) -> list[RevisionRef]:
    bad = _error(
        ErrorCode.B_INVALID_REQUEST,
        f"items must be 1..{MAX_LOOKUP_ITEMS} of (document_id, document_version, "
        "generation_id, chunk_ids?)",
    )
    if not isinstance(items, list | tuple) or not 1 <= len(items) <= MAX_LOOKUP_ITEMS:
        raise bad
    out = []
    for item in items:
        if isinstance(item, tuple) and len(item) in (3, 4):
            item = dict(zip(RevisionRef.model_fields, item, strict=False))
        try:
            out.append(RevisionRef.model_validate(item))
        except ValidationError:
            raise bad from None
    return out


def lookup_by_revision(
    ctx: SearchContext,
    items: Sequence[RevisionRef | Mapping[str, Any] | tuple],
    *,
    include_superseded: bool = False,
) -> RevisionLookupResponse:
    """ChunkRecord + ChunkOrigin of exact revisions, for the platform's source registry (D and E
    reach B through it, never through B's tables).

    Same permission filter as search. Items the caller may not read, unknown items and replaced or
    deleted generations are all absent, with no count. A chunk without a valid source map is left
    out. Items keep the request order; chunks follow `chunk_ids`, else section and ordinal."""
    with _observed("lookup_by_revision", ctx) as obs:
        ctx = _require_context(ctx)
        refs = _check_items(items)

        def work(conn: _Deadlined, active: ActiveEmbedding):
            perm, params = _permission_sql(ctx, active, include_superseded)
            found, total = [], 0
            for ref in refs:  # one query per item, whether or not the caller may see it
                only = "" if ref.chunk_ids is None else " AND chunks.chunk_id = ANY(%s)"
                sql = (
                    f"SELECT {_select_columns(active)}, o.origin FROM chunks "
                    "JOIN chunk_origins o ON o.chunk_id = chunks.chunk_id "
                    f"WHERE {perm} AND chunks.document_id = %s AND chunks.document_version = %s "
                    f"AND chunks.generation_id = %s{only} "
                    "ORDER BY chunks.page_start NULLS LAST, chunks.section_path, chunks.ordinal, "
                    "chunks.chunk_id LIMIT %s"
                )
                args = [*params, ref.document_id, ref.document_version, ref.generation_id]
                if ref.chunk_ids is not None:
                    args.append(list(ref.chunk_ids))
                rows = conn.execute(sql, [*args, MAX_LOOKUP_CHUNKS + 1]).fetchall()
                total += len(rows)
                if total > MAX_LOOKUP_CHUNKS:  # refuse, never truncate
                    raise _error(
                        ErrorCode.B_INVALID_REQUEST,
                        f"more than {MAX_LOOKUP_CHUNKS} chunks requested: pass chunk_ids",
                    )
                found.append(rows)
            return found

        found, active = _run(work, obs)
        out: list[LookupItem] = []
        all_kept: list[tuple] = []
        for ref, rows in zip(refs, found, strict=True):
            chunks: dict[str, LookupChunk] = {}
            for row in _verified(ctx, active, include_superseded, rows, obs):
                record = _record(row)
                origin = _checked_origin(ctx, record, row[_NCOLS])
                if origin is not None:
                    chunks[record.chunk_id] = LookupChunk(chunk=record, origin=origin)
                    all_kept.append(row)
            order = chunks if ref.chunk_ids is None else dict.fromkeys(ref.chunk_ids)
            ordered = [chunks[i] for i in order if i in chunks]
            if ordered:
                out.append(
                    LookupItem(
                        document_id=ref.document_id,
                        document_version=ref.document_version,
                        generation_id=ref.generation_id,
                        chunks=ordered,
                    )
                )
        _finish(obs, all_kept, SearchFilters(include_superseded=include_superseded))
        return RevisionLookupResponse(
            request_id=ctx.request_id,
            index_version=_index_version(active.version, [i.generation_id for i in out]),
            embedding_version=active.version,
            items=out,
            took_ms=obs.took_ms(),
        )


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
    """The parent (section) text of a chunk, or None. The parent has no ACL of its own and its
    text joins all its children, so it is returned only if the child is visible to the caller
    AND every other chunk of the section is in the caller's tenant and ACL. Otherwise expansion
    is refused whole: the text is never cut or partly returned."""
    with _observed("get_parent", ctx) as obs:
        ctx = _require_context(ctx)
        if not isinstance(chunk_id, str) or not chunk_id:
            raise _error(ErrorCode.B_INVALID_REQUEST, "chunk_id must be a non-empty string")

        def work(conn: _Deadlined, active: ActiveEmbedding):
            perm, params = _permission_sql(ctx, active, include_superseded)
            sql = (
                f"SELECT {_select_columns(active)}, p.parent_id, p.document_id, "
                "p.document_version, p.tenant_id, p.text, p.section_path, p.page_start, "
                "p.page_end FROM chunks JOIN parent_chunks p ON p.parent_id = chunks.parent_id "
                f"WHERE chunks.chunk_id = %s AND p.tenant_id = chunks.tenant_id AND {perm} "
                "AND NOT EXISTS (SELECT 1 FROM chunks s "
                "WHERE s.document_id = chunks.document_id "
                "AND s.document_version = chunks.document_version "
                "AND s.parent_id = chunks.parent_id "
                "AND (s.tenant_id <> %s OR NOT (s.access_control && %s::text[])))"
            )
            args = [chunk_id, *params, ctx.tenant_id, list(ctx.principals)]
            return conn.execute(sql, args).fetchall()

        rows, active = _run(work, obs)
        kept = _verified(ctx, active, include_superseded, rows, obs)
        _finish(obs, kept, SearchFilters(include_superseded=include_superseded))
        for row in kept:
            pid, doc, ver, tenant, text, path, p0, p1 = row[_NCOLS:]
            if tenant != ctx.tenant_id:  # the parent row must belong to the caller's tenant too
                obs.acl_dropped += 1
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
    with _observed("get_neighbors", ctx) as obs:
        ctx = _require_context(ctx)
        if not isinstance(chunk_id, str) or not chunk_id:
            raise _error(ErrorCode.B_INVALID_REQUEST, "chunk_id must be a non-empty string")
        for n in (before, after):
            if isinstance(n, bool) or not isinstance(n, int) or not 0 <= n <= MAX_NEIGHBORS:
                raise _error(
                    ErrorCode.B_INVALID_REQUEST, f"before/after must be integers 0..{MAX_NEIGHBORS}"
                )

        def work(conn: _Deadlined, active: ActiveEmbedding):
            perm, params = _permission_sql(ctx, active, include_superseded)
            sql = (
                f"SELECT {_select_columns(active)} FROM chunks JOIN chunks a ON a.chunk_id = %s "
                "AND a.document_id = chunks.document_id "
                "AND a.document_version = chunks.document_version "
                "AND a.generation_id = chunks.generation_id "
                "AND a.section_path = chunks.section_path AND a.tenant_id = chunks.tenant_id "
                "AND a.access_control && %s::text[] "
                "AND chunks.chunk_id <> a.chunk_id "
                "AND chunks.ordinal BETWEEN a.ordinal - %s AND a.ordinal + %s "
                f"WHERE {perm} ORDER BY chunks.ordinal"
            )
            return conn.execute(
                sql, [chunk_id, list(ctx.principals), before, after, *params]
            ).fetchall()

        rows, active = _run(work, obs)
        kept = _verified(ctx, active, include_superseded, rows, obs)
        _finish(obs, kept, SearchFilters(include_superseded=include_superseded))
        return [_record(r) for r in kept]


# --- embed_query / active version -------------------------------------------------------------


def active_embedding_version() -> str:
    """The embedding version being served (index_config, else the embedder's default)."""
    try:
        with db.connect() as conn:
            return load_active(conn).version
    except (psycopg.Error, ValueError):
        return default_active().version


def embed_query(text: str, *, model=None, **kwargs) -> list[float]:
    """Query vector for the ACTIVE embedding (after a re-embedding flip, the new model).
    Same model, instruction prefix and L2 normalisation as M3. Prefer `embed_query_versioned`:
    a vector without its version cannot be checked."""
    with _observed("embed_query", None) as obs:
        if model is not None:
            return _embed_query(text, model=model, **kwargs)
        try:
            with db.connect() as conn:
                active = load_active(conn)
        except (psycopg.Error, ValueError):
            active = default_active()
        obs.embedding_version = active.version
        return _embed_for(active, text, None, **kwargs)


def embed_query_versioned(text: str, *, model=None) -> QueryEmbedding:
    """{vector, embedding_version}: the active version is read ONCE, from the database, and the
    text is embedded with that model. Pass both to `vector_search`. Unlike `embed_query` it
    never guesses the version: an unreachable database is B_BACKEND_UNAVAILABLE."""
    with _observed("embed_query_versioned", None) as obs:
        _check_text(text if isinstance(text, str) else None)
        try:
            with db.connect() as conn:
                active = load_active(conn, refresh=True)
        except (psycopg.Error, ValueError) as exc:
            audit_log.error("database unavailable: %s", type(exc).__name__)
            raise _error(
                ErrorCode.B_BACKEND_UNAVAILABLE, "database unavailable", retryable=True
            ) from None
        obs.embedding_version = active.version
        return QueryEmbedding(
            vector=_embed_for(active, text, model), embedding_version=active.version
        )


def _embed_for(active: ActiveEmbedding, text: str, model, **kwargs) -> list[float]:
    """Embed `text` for exactly this embedding."""
    try:
        if model is None and active.version != default_active().version:
            from component_b.embedder.model import named_model

            model = named_model(active.model, active.revision)
        if model is not None:
            kwargs = {"model": model, "dimension": active.dim, **kwargs}
        return _embed_query(text, **kwargs)
    except BException:
        raise
    except Exception as exc:  # the model could not be loaded
        raise _error(
            ErrorCode.B_EMBED_FAILED,
            f"query embedding failed: {type(exc).__name__}",
            retryable=True,
        ) from None


# --- health ---------------------------------------------------------------------------------

EXPECTED_INDEXES = (
    "chunks_embedding_hnsw",
    "chunks_bm25",
    "chunks_access_control_gin",
    "chunks_tenant_status_latest",
)


def health() -> HealthStatus:
    """Active embedding version, chunk counts by status, and index status. Never raises: a
    database that cannot be reached is reported as status "down"; one that fails the readiness
    check as "not_ready", with the reasons in `problems`; an index that is missing or
    still building is "degraded" (vector search then answers B_BACKEND_UNAVAILABLE, keyword
    search keeps working)."""
    with _observed("health", None) as obs:
        active = default_active()
        try:
            with db.connect(vector=False) as conn, conn.transaction():
                conn.execute("SELECT set_config('statement_timeout', '5000', true)")
                reasons = readiness.check(conn)
                readiness.remember(None if reasons else db.settings())
                if reasons:
                    try:
                        with conn.transaction():
                            active = load_active(conn)
                    except (psycopg.Error, ValueError, KeyError, TypeError, AttributeError):
                        pass  # the reasons already say what is wrong
                    obs.embedding_version = active.version
                    return HealthStatus(
                        status="not_ready",
                        embedding_version=active.version,
                        counts_by_status={},
                        stale_embedding_chunks=0,
                        indexes={},
                        problems=reasons,
                    )
                active = load_active(conn)
                obs.embedding_version = active.version
                counts = dict(conn.execute("SELECT status, count(*) FROM chunks GROUP BY status"))
                by_state = dict(conn.execute("SELECT state, documents FROM document_state_counts"))
                stale = conn.execute(
                    f"SELECT count(*) FROM chunks WHERE chunks.{active.version_column} "
                    "IS DISTINCT FROM %s",
                    (active.version,),
                ).fetchone()[0]
                wanted = list(dict.fromkeys([*EXPECTED_INDEXES, active.index_name]))
                present = dict(
                    conn.execute(
                        "SELECT c.relname, i.indisvalid AND i.indisready FROM pg_index i "
                        "JOIN pg_class c ON c.oid = i.indexrelid WHERE c.relname = ANY(%s)",
                        (wanted,),
                    )
                )
        except (psycopg.Error, ValueError) as exc:
            return HealthStatus(
                status="down",
                embedding_version=active.version,
                counts_by_status={},
                stale_embedding_chunks=0,
                indexes={n: "missing" for n in EXPECTED_INDEXES},
                problems=[f"database unavailable: {type(exc).__name__}"],
            )
        indexes = {
            n: ("missing" if n not in present else "valid" if present[n] else "invalid")
            for n in wanted
        }
        problems = [f"index {n} is {s}" for n, s in indexes.items() if s != "valid"]
        if stale:
            problems.append(f"{stale} chunks have an embedding version other than {active.version}")
        obs.returned = sum(int(v) for v in counts.values())
        return HealthStatus(
            status="ok" if not problems else "degraded",
            embedding_version=active.version,
            counts_by_status={str(k): int(v) for k, v in counts.items()},
            documents_by_state={str(k): int(v) for k, v in by_state.items()},
            stale_embedding_chunks=int(stale),
            indexes=indexes,
            problems=problems,
        )
