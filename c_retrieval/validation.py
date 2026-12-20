from .config import Config
from .errors import RetrievalError
from .models import RetrievalRequest


def validate(request: RetrievalRequest, config: Config) -> None:
    ident = request.identity
    if ident is None or not ident.user_id or not ident.tenant_id or not ident.subjects:
        raise RetrievalError("missing_identity", "Trusted identity is required.")
    q = request.query
    if not isinstance(q, str) or not q.strip():
        raise RetrievalError("invalid_query", "Query is empty.")
    if len(q) > config.query_max_chars:
        raise RetrievalError("invalid_query", f"Query is longer than {config.query_max_chars} characters.")
    if request.budget is None or request.budget.deadline_ms <= 0:
        raise RetrievalError("invalid_budget", "A positive deadline_ms is required.")
    if request.refinement is not None and request.refinement.attempt < 1:
        raise RetrievalError("invalid_query", "Refinement attempt must be 1 or higher.")
