"""Offline C and D contract examples for repeatable evaluation."""

from dataclasses import dataclass, replace

from .contracts import Context, Identity
from .controller import Assessment, Retrieval
from .grounding import Package, Requirement
from .sources import Anchor, Source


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
        src = Source(
            chunk,
            "leave",
            "v2",
            3,
            self.text,
            "demo",
            frozenset({"hr" if self.name == "restricted" else "staff"}),
            "public",
        )
        if self.name != "table":
            return src
        return replace(
            src,
            cell="t1:r1:c2",
            anchors=(Anchor("b1", "page", 3, 3),),
            representation_id="demo",
            policy_version="demo",
            expires_at=4102444800.0,
            content_hash="sha256:" + "a" * 64,
            provenance="fixture",
        )

    def assess(self, context: Context, hits: Retrieval) -> Assessment:
        src = self.lookup(context.identity, hits.references[0])
        if not src:
            return Assessment("error")
        ref = src.citation()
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
