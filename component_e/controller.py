"""Offline fixture execution. No answer publication."""

from dataclasses import dataclass, replace
from typing import Literal, Protocol

from .contracts import Context, Identity, Outcome, Request, Run, Stage
from .store import Store


@dataclass(frozen=True)
class Retrieval:
    status: Literal["completed", "empty", "exhausted", "error"]
    references: tuple[str, ...] = ()


@dataclass(frozen=True)
class Assessment:
    status: Literal["sufficient", "insufficient", "error"]
    reference: str = ""
    value: str = ""


class Retriever(Protocol):
    def retrieve(self, context: Context) -> Retrieval: ...


class Assessor(Protocol):
    def assess(self, context: Context, hits: Retrieval) -> Assessment: ...


QUESTION = "What is the fixture color?"
REFERENCE = "fixture:color:v1"


class MockC:
    def retrieve(self, context: Context) -> Retrieval:
        if context.request.query == QUESTION:
            return Retrieval("completed", (REFERENCE,))
        return Retrieval("empty")


class MockD:
    def assess(self, context: Context, hits: Retrieval) -> Assessment:
        if REFERENCE in hits.references:
            return Assessment("sufficient", REFERENCE, "blue")
        return Assessment("insufficient")


def execute(
    store: Store, identity: Identity, request: Request, c: Retriever, d: Assessor
) -> Run:
    context, created = store.admit(identity, request)
    run = context.run
    if not created:
        return run

    def finish(outcome: Outcome) -> Run:
        terminal = store.advance(run, Stage.TERMINAL, "finish", outcome)
        return store.advance(terminal, Stage.FINALIZING, "finalize")

    run = store.advance(run, Stage.RETRIEVING, "retrieve")
    try:
        hits = c.retrieve(replace(context, run=run))
    except (OSError, ValueError, RuntimeError):
        return finish(Outcome.FAILED)
    if hits.status in ("empty", "exhausted"):
        return finish(Outcome.ABSTAINED)
    if hits.status != "completed":
        return finish(Outcome.FAILED)
    run = store.advance(run, Stage.ASSESSING, "assess")
    try:
        evidence = d.assess(replace(context, run=run), hits)
    except (OSError, ValueError, RuntimeError):
        return finish(Outcome.FAILED)
    if evidence.status == "insufficient":
        return finish(Outcome.ABSTAINED)
    if evidence.status != "sufficient":
        return finish(Outcome.FAILED)
    run = store.advance(run, Stage.EVIDENCE_READY, "ready")
    run = store.advance(run, Stage.ROUTING, "route")
    if request.query != QUESTION:
        return finish(Outcome.ABSTAINED)
    run = store.advance(run, Stage.GENERATING, "extract")
    candidate = (evidence.value, evidence.reference)
    run = store.advance(run, Stage.VERIFYING, "verify")
    if candidate != ("blue", REFERENCE) or REFERENCE not in hits.references:
        return finish(Outcome.ABSTAINED)
    run = store.advance(run, Stage.OUTPUT_CHECK, "check")
    if store.clock() >= run.deadline_ms:
        return finish(Outcome.FAILED)
    run = store.advance(run, Stage.COMMITTING, "commit")
    return finish(Outcome.VERIFIED)
