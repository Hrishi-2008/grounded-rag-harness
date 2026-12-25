"""Raisable wrapper around the BError contract (docs/component_b.md section 8)."""

from typing import NoReturn

from .contracts import BError, DocumentState, ErrorCode


class BException(Exception):  # noqa: N818 - name mirrors the BError contract
    """Exception carrying a `BError`. `raise BException(BError(...))` or use `raise_b`."""

    def __init__(self, error: BError) -> None:
        super().__init__(f"{error.error_code}: {error.message}")
        self.error = error

    @property
    def error_code(self) -> ErrorCode:
        return self.error.error_code


def raise_b(
    code: ErrorCode,
    message: str,
    *,
    stage: str,
    retryable: bool = False,
    document_id: str | None = None,
    document_version: str | None = None,
    resulting_state: DocumentState | None = None,
) -> NoReturn:
    raise BException(
        BError(
            error_code=code,
            message=message,
            retryable=retryable,
            stage=stage,
            document_id=document_id,
            document_version=document_version,
            resulting_state=resulting_state,
        )
    )
