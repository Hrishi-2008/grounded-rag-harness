"""Component A's NormalizedDocument contract v1.0, pinned at A commit 8de33b3."""

from .errors import ErrorCode, WarningCode
from .output import (
    Block,
    Location,
    NormalizedDocument,
    Page,
    PageError,
    PageWarning,
    Provenance,
    Table,
)

__all__ = [
    "Block",
    "ErrorCode",
    "Location",
    "NormalizedDocument",
    "Page",
    "PageError",
    "PageWarning",
    "Provenance",
    "Table",
    "WarningCode",
]
