"""Contract v1.0 models: IngestionRequest in, NormalizedDocument to B, OutcomeRecord kept in A."""
from app.schemas.errors import ErrorCode, IngestionError, OutcomeRecord, Retry, WarningCode
from app.schemas.input import IngestionRequest
from app.schemas.output import NormalizedDocument, releasable

__all__ = ["ErrorCode", "IngestionError", "IngestionRequest", "NormalizedDocument", "OutcomeRecord",
           "Retry", "WarningCode", "releasable"]
