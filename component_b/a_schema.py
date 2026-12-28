"""The one place where B takes Component A's schema from. B never redefines A's fields.

The classes come from the pinned copy in `component_b.upstream.a_contract` (temporary, until A
publishes a package), so B imports none of A's scanner or OCR code, needs no top-level `app`
package and never changes sys.path. Hand B A's record as JSON or a dict (`load_component_a`):
an instance of A's own class is a different type and is refused.
"""

from component_b.upstream.a_contract import (
    Block,
    Location,
    NormalizedDocument,
    Page,
    PageError,
    PageWarning,
    Provenance,
    Table,
    WarningCode,
)

__all__ = [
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
