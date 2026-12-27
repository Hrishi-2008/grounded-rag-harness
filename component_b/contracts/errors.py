"""Error contract (docs/component_b.md section 8)."""

from pydantic import Field

from .document import Strict
from .enums import DocumentState, ErrorCode


class BError(Strict):
    """The error envelope. Raised inside `component_b.errors.BException`; `message` names ids,
    fields and limits only, never document text."""

    error_code: ErrorCode
    message: str
    retryable: bool
    stage: str = Field(description="Pipeline stage, e.g. 'M1_metadata'.")
    document_id: str | None = None
    document_version: str | None = None
    request_id: str | None = None
    resulting_state: DocumentState | None = None
