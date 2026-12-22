"""Explicit, offline C/D inputs. No simulated internal verdicts."""

from .contracts import Context, Identity
from .controller import Assessment, Retrieval
from .grounding import Package, Requirement
from .sources import Citation, Source

QUESTION = "What is the fixture color?"
REFERENCE = "fixture:color:v1"


def lookup(identity: Identity, chunk: str) -> Source | None:
    if chunk != REFERENCE:
        return None
    return Source(
        chunk,
        "palette",
        "v1",
        1,
        "blue",
        identity.tenant_id,
        identity.subjects,
        "public",
    )


class MockC:
    def retrieve(self, context: Context) -> Retrieval:
        if context.request.query == QUESTION:
            return Retrieval("completed", (REFERENCE,))
        return Retrieval("empty")


class MockD:
    def assess(self, context: Context, hits: Retrieval) -> Assessment:
        source = lookup(context.identity, REFERENCE)
        if not source or REFERENCE not in hits.references:
            return Assessment("insufficient")
        ref = Citation(
            REFERENCE, "palette", "v1", 1, source.digest, 0, len(source.text)
        )
        return Assessment(
            "sufficient",
            package=Package("v1", (Requirement("color", "supported", (ref,)),)),
        )
