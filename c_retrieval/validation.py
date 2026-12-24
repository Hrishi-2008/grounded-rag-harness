from .config import Config
from .errors import RetrievalError
from .models import RetrievalRequest


def _non_blank_str(val: object) -> bool:
    return isinstance(val, str) and bool(val.strip())


def validate(request: RetrievalRequest, config: Config) -> None:
    ident = request.identity
    if (
        ident is None
        or not _non_blank_str(ident.user_id)
        or not _non_blank_str(ident.tenant_id)
        or not ident.subjects
        or any(not _non_blank_str(s) for s in ident.subjects)
    ):
        raise RetrievalError("missing_identity", "Trusted identity is required.")
    if not _non_blank_str(request.request_id):
        raise RetrievalError("invalid_query", "A non-empty request_id is required.")
    q = request.query
    if not isinstance(q, str) or not q.strip():
        raise RetrievalError("invalid_query", "Query is empty.")
    if len(q) > config.query_max_chars:
        raise RetrievalError("invalid_query", f"Query is longer than {config.query_max_chars} characters.")
    b = request.budget
    if (
        b is None
        or isinstance(b.deadline_ms, bool)
        or not isinstance(b.deadline_ms, int)
        or b.deadline_ms <= 0
        or isinstance(b.max_chunks, bool)
        or not isinstance(b.max_chunks, int)
        or b.max_chunks <= 0
    ):
        raise RetrievalError("invalid_budget", "Positive integer deadline_ms and max_chunks are required.")
    if request.refinement is not None and (
        isinstance(request.refinement.attempt, bool)
        or not isinstance(request.refinement.attempt, int)
        or request.refinement.attempt < 1
    ):
        raise RetrievalError("invalid_query", "Refinement attempt must be 1 or higher.")
