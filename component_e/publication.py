import json
from dataclasses import asdict, dataclass, field, replace
from uuid import UUID, uuid4

from .budget import Purpose
from .contracts import HarnessError, Identity, Outcome, Run
from .controls import Policy
from .grounding import Package, Report
from .rails import DEFAULT_RAILS, Rails
from .sources import Citation, Resolver, resolve

QUESTION = "What is the fixture color?"
REFERENCE = "fixture:color:v1"


@dataclass(frozen=True)
class VerifiedAnswer:
    value: str
    citation: str


def verify(
    query: str, value: str, reference: str, sources: tuple[str, ...]
) -> VerifiedAnswer | None:
    if (
        query == QUESTION
        and value == "blue"
        and reference == REFERENCE
        and REFERENCE in sources
    ):
        return VerifiedAnswer("blue", REFERENCE)
    return None


@dataclass(frozen=True)
class Segment:
    segment_id: str
    text: str
    claim_id: str
    evidence_id: str
    evidence_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Envelope:
    schema_version: int
    status: Outcome
    answer_segments: tuple[Segment, ...]
    citations: tuple[str, ...]
    limitations: tuple[str, ...]
    next_steps: tuple[str, ...]
    claim_verification: tuple[tuple[str, str], ...]
    disposition_reason_code: str
    trace_id: str
    receipt_id: str
    sources: tuple[Citation, ...] = ()
    verification_id: str | None = None
    revision: str | None = None


def build(run: Run, status: Outcome, answer: VerifiedAnswer | None = None) -> Envelope:
    if (status in (Outcome.VERIFIED, Outcome.PARTIAL)) != (answer is not None):
        raise HarnessError("UNSUPPORTED_RESPONSE")
    return Envelope(
        1,
        status,
        (Segment("s1", answer.value, "c1", answer.citation),) if answer else (),
        (answer.citation,) if answer else (),
        ("Insufficient evidence.",)
        if status in (Outcome.ABSTAINED, Outcome.PARTIAL)
        else (),
        ("Clarify your question.",) if status is Outcome.CLARIFICATION_REQUIRED else (),
        (("c1", "verified"),) if answer else (),
        "FIXTURE_VERIFIED" if answer else status.name,
        run.trace_id,
        uuid4().hex,
    )


def assemble(run: Run, package: Package, report: Report) -> Envelope:
    if (
        not report.matches(package)
        or not report.approved
        or report.revision != package.revision
    ):
        raise HarnessError("NO_VERIFIED_ANSWER")
    requirements = {req.key: req for req in package.requirements}
    segments = []
    sources: list[Citation] = []
    limits = []
    for i, claim in enumerate(report.approved, 1):
        req = requirements[claim.key]
        if req.status != "supported" or claim.chunks != tuple(
            c.chunk for c in req.citations
        ):
            raise HarnessError("INVALID_VERIFICATION")
        segments.append(
            Segment(f"s{i}", claim.text, f"c{i}", claim.chunks[0], claim.chunks)
        )
        sources.extend(req.citations)
    if any(req.status == "conflicting" for req in package.requirements):
        limits.append("Available sources disagree on part of this question.")
    if len(segments) < len(requirements):
        limits.append(
            "The available evidence does not establish every requested detail."
        )
    status = Outcome.PARTIAL if limits else Outcome.VERIFIED
    return Envelope(
        2,
        status,
        tuple(segments),
        tuple(dict.fromkeys(c.chunk for c in sources)),
        tuple(limits),
        (),
        tuple((seg.claim_id, "verified") for seg in segments),
        status.name,
        run.trace_id,
        uuid4().hex,
        tuple(sources),
        report.verification_id,
        report.revision,
    )


def revalidate(
    identity: Identity,
    sources: tuple[Citation, ...],
    lookup: Resolver | None,
    rails: Rails,
    policy: Policy,
) -> None:
    if not lookup or not sources:
        raise HarnessError("SOURCE_UNAVAILABLE")
    for ref in sources:
        source = resolve(identity, ref, lookup, rails)
        policy.authorize(Purpose.PUBLISH, source.classification)


@dataclass(frozen=True)
class PublishableResponse:
    envelope: Envelope
    _approved: Envelope | None = field(default=None, init=False, repr=False)

    @classmethod
    def _from_report(
        cls, run: Run, package: Package, report: Report, rails: Rails
    ) -> "PublishableResponse":
        envelope = assemble(run, package, report)
        for segment in envelope.answer_segments:
            rails.check(segment.text)
        rails.check(package.revision)
        response = cls(envelope)
        object.__setattr__(response, "_approved", envelope)
        return response

    def serialize(self, run: Run, status: Outcome) -> str:
        if self.envelope.schema_version == 2:
            if (
                self._approved is not self.envelope
                or self.envelope.trace_id != run.trace_id
                or self.envelope.status != status
            ):
                raise HarnessError("OUTPUT_REJECTED")
            return json.dumps(asdict(self.envelope), sort_keys=True)
        expected = build(
            run,
            status,
            VerifiedAnswer("blue", REFERENCE)
            if status in (Outcome.VERIFIED, Outcome.PARTIAL)
            else None,
        )
        if UUID(self.envelope.receipt_id).hex != self.envelope.receipt_id:
            raise HarnessError("INVALID_RECEIPT")
        if replace(self.envelope, receipt_id=expected.receipt_id) != expected:
            raise HarnessError("OUTPUT_REJECTED")
        for segment in self.envelope.answer_segments:
            DEFAULT_RAILS.check(segment.text)
        return json.dumps(asdict(self.envelope), sort_keys=True)
