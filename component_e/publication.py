import json
from dataclasses import asdict, dataclass, replace
from uuid import UUID, uuid4

from .contracts import HarnessError, Outcome, Run
from .rails import DEFAULT_RAILS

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
        status.name,
        run.trace_id,
        uuid4().hex,
    )


@dataclass(frozen=True)
class PublishableResponse:
    envelope: Envelope

    def serialize(self, run: Run, status: Outcome) -> str:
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
