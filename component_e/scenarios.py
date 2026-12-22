"""Offline C and D contract examples for repeatable evaluation."""

from dataclasses import dataclass, replace

from .contracts import Context, Identity
from .controller import Assessment, Retrieval
from .grounding import Package, Requirement
from .sources import Citation, Source


@dataclass(frozen=True)
class Scenario:
    name: str
    text: str = "Staff receive 24 days after probation."

    def retrieve(self, context: Context) -> Retrieval:
        if self.name == "timeout":
            raise TimeoutError
        if self.name == "failure":
            return Retrieval("error")
        if self.name == "missing":
            return Retrieval("empty")
        return Retrieval("completed", ("policy",))

    def lookup(self, identity: Identity, chunk: str) -> Source | None:
        if chunk != "policy":
            return None
        return Source(
            chunk,
            "leave",
            "v2",
            3,
            self.text,
            "demo",
            frozenset({"hr" if self.name == "restricted" else "staff"}),
            "public",
            "B3" if self.name == "table" else None,
        )

    def assess(self, context: Context, hits: Retrieval) -> Assessment:
        src = self.lookup(context.identity, hits.references[0])
        if not src:
            return Assessment("error")
        ref = Citation(
            src.chunk,
            src.document,
            src.version,
            src.page,
            src.digest,
            0,
            len(src.text),
            src.cell,
        )
        if self.name == "stale":
            ref = replace(ref, version="v1")
        if self.name == "citation":
            ref = replace(ref, page=9)
        req = Requirement("leave", "supported", (ref,), synthesize=self.name == "live")
        items: tuple[Requirement, ...] = (req,)
        if self.name == "ambiguous":
            items = (Requirement("leave", "ambiguous"),)
        if self.name == "partial":
            items += (Requirement("carry", "missing"),)
        if self.name == "conflict":
            items += (Requirement("carry", "conflicting"),)
        if self.name == "malformed":
            items = (req, req)
        return Assessment("sufficient", package=Package("r2", items))
