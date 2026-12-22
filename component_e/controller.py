from dataclasses import dataclass, replace
from threading import Event
from typing import Literal, Protocol

from .budget import Ledger, Purpose
from .contracts import Context, HarnessError, Identity, Outcome, Request, Run, Stage
from .controls import Controls, Policy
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
    missing: tuple[str, ...] = ()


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


DEFAULT_POLICY = Policy()


def execute(
    store: Store,
    identity: Identity,
    request: Request,
    c: Retriever,
    d: Assessor,
    *,
    cancellation: Event | None = None,
    policy: Policy = DEFAULT_POLICY,
) -> Run:
    context, created = store.admit(identity, request)
    run = context.run
    if not created:
        return run
    controls = Controls(Ledger(run.deadline_ms, store.clock), cancellation or Event())
    context = replace(context, controls=controls)

    def move(stage: Stage, purpose: Purpose | None = None) -> None:
        nonlocal run
        controls.check()
        key = f"{stage}:{run.version}"
        if purpose:
            policy.authorize(purpose, "public")
            controls.charge(key, purpose)
        run = store.advance(run, stage, key)

    def finish(outcome: Outcome) -> Run:
        terminal = store.advance(run, Stage.TERMINAL, "finish", outcome)
        return store.advance(terminal, Stage.FINALIZING, "finalize")

    try:
        seen: set[str] = set()
        for attempt in range(1, 4):
            move(Stage.RETRIEVING, Purpose.RETRIEVE)
            context = replace(
                context, run=run, attempt=attempt, seen=tuple(sorted(seen))
            )
            hits = c.retrieve(context)
            controls.check()
            if hits.status in ("empty", "exhausted"):
                return finish(Outcome.ABSTAINED)
            if hits.status != "completed":
                return finish(Outcome.FAILED)
            if not set(hits.references).difference(seen):
                return finish(Outcome.ABSTAINED)
            seen.update(hits.references)
            move(Stage.ASSESSING, Purpose.ASSESS)
            evidence = d.assess(replace(context, run=run), hits)
            controls.check()
            if evidence.status == "sufficient":
                break
            if evidence.status != "insufficient":
                return finish(Outcome.FAILED)
            if not evidence.missing or attempt == 3:
                return finish(Outcome.ABSTAINED)
            context = replace(context, missing=evidence.missing)
            move(Stage.REFINING)
        move(Stage.EVIDENCE_READY)
        move(Stage.ROUTING)
        if request.query != QUESTION:
            return finish(Outcome.ABSTAINED)
        move(Stage.GENERATING, Purpose.GENERATE)
        candidate = evidence.value
        move(Stage.VERIFYING, Purpose.VERIFY)
        if candidate != candidate.strip():
            move(Stage.CORRECTING, Purpose.CORRECT)
            candidate = candidate.strip()
            move(Stage.VERIFYING, Purpose.VERIFY)
        if (
            candidate != "blue"
            or evidence.reference != REFERENCE
            or REFERENCE not in hits.references
        ):
            return finish(Outcome.ABSTAINED)
        move(Stage.OUTPUT_CHECK, Purpose.PUBLISH)
        move(Stage.COMMITTING)
        controls.check()
        return finish(Outcome.VERIFIED)
    except (OSError, ValueError, RuntimeError) as exc:
        if isinstance(exc, HarnessError) and exc.code == "CANCELLED":
            return finish(Outcome.CANCELLED)
        return finish(Outcome.FAILED)
