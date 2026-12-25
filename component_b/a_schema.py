"""The one place where Component A's schema is imported. B never redefines A's fields.

A's modules import each other as the top-level package `app` (e.g. `from app.schemas.errors
import ...`), so `component_a.app.schemas.output` cannot be imported directly: it would fail on
`import app`. We therefore put `component_a/` on sys.path (appended, so it never shadows anything)
and import A's package as `app`. Only A's schema modules are used; they need nothing but pydantic.
"""

import sys
from pathlib import Path

A_ROOT = Path(__file__).resolve().parents[1] / "component_a"
if str(A_ROOT) not in sys.path:
    sys.path.append(str(A_ROOT))

from app.schemas.errors import WarningCode  # noqa: E402
from app.schemas.output import (  # noqa: E402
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
    "A_ROOT",
    "Block",
    "Location",
    "NormalizedDocument",
    "Page",
    "PageError",
    "PageWarning",
    "Provenance",
    "Table",
    "WarningCode",
]
