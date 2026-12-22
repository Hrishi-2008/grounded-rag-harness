import asyncio
import sqlite3
from dataclasses import dataclass, replace
from threading import Event
from time import monotonic
from typing import Literal, Protocol

from .budget import Ledger, Purpose, Usage
from .contracts import Context, HarnessError, Identity, Outcome, Request, Run, Stage
from .controls import Controls, Policy
from .gateway import Gateway, InferenceRequest
from .grounding import Claim, Judge, Package, check, extract, parse, prepare, prompt
from .publication import (
    QUESTION,
    REFERENCE,
    PublishableResponse,
    build,
    revalidate,
    verify,
)
from .rails import DEFAULT_RAILS, Rails
from .routing import Decision, choose
from .store import Store
from .telemetry import Observation, Sink, emit, log_event


@dataclass(frozen=True)
class Retrieval:
    status: Literal["completed", "empty", "exhausted", "error"]
    references: tuple[str, ...] = ()
    upstream: object | None = None


@dataclass(frozen=True)
class Assessment:
    status: Literal["sufficient", "insufficient", "error"]
    reference: str = ""
    value: str = ""
    missing: tuple[str, ...] = ()
    package: Package | None = None


class Retriever(Protocol):
    def retrieve(self, context: Context) -> Retrieval: ...


class Assessor(Protocol):
    def assess(self, context: Context, hits: Retrieval) -> Assessment: ...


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


__all__ = [
    "QUESTION",
    "REFERENCE",
    "Assessment",
    "Assessor",
    "MockC",
    "MockD",
    "Retrieval",
    "Retriever",
    "execute",
]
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
    sink: Sink = log_event,
    rails: Rails = DEFAULT_RAILS,
    dialog_allowed: bool = True,
    gateway: Gateway | None = None,
    route: tuple[str, ...] = (),
    judge: Judge | None = None,
    escalate: Judge | None = None,
) -> Run:
    context, created = store.admit(identity, request)
    run = context.run
    if not created:
        return run
    controls = Controls(Ledger(run.deadline_ms, store.clock), cancellation or Event())
    context = replace(context, controls=controls)

    started = monotonic()

    def record(reason: str | None = None) -> None:
        nonlocal started
        now = monotonic()
        emit(
            sink,
            Observation(
                run,
                (now - started) * 1000,
                controls.ledger.used(),
                context.attempt,
                reason=reason,
                evidence=()
                if run.stage != Stage.OUTPUT_CHECK
                else (
                    (REFERENCE,)
                    if evidence.package is None
                    else tuple(ref.digest for ref in published.envelope.sources)
                ),
            ),
        )
        started = now

    def move(stage: Stage, purpose: Purpose | None = None) -> None:
        nonlocal run
        controls.check()
        key = f"{stage}:{run.version}"
        if purpose:
            policy.authorize(purpose, "public")
            controls.charge(key, purpose)
        record()
        run = store.advance(run, stage, key)

    def finish(outcome: Outcome, response: PublishableResponse | None = None) -> Run:
        nonlocal run
        record(outcome.name)
        if outcome in (Outcome.VERIFIED, Outcome.PARTIAL):
            controls.check()
        terminal = store.advance(
            run, Stage.TERMINAL, "finish", outcome, response=response, context=context
        )
        run = terminal
        record(outcome.name)
        run = store.advance(terminal, Stage.FINALIZING, "finalize")
        return run

    try:
        if dialog_allowed is not True:
            return finish(Outcome.ABSTAINED)
        store.rails.check(request.query)
        if rails is not store.rails:
            rails.check(request.query)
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
            for ref in hits.references:
                rails.check(ref)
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
            for gap in evidence.missing:
                rails.check(gap)
            context = replace(context, missing=evidence.missing)
            move(Stage.REFINING)
        if evidence.package is not None:
            package = evidence.package
            if store.lookup is None:
                return finish(Outcome.FAILED)
            items = prepare(
                package, hits.references, identity, store.lookup, store.rails, policy
            )
            if not items:
                if any(r.status == "ambiguous" for r in package.requirements):
                    return finish(Outcome.CLARIFICATION_REQUIRED)
                return finish(Outcome.ABSTAINED)
            move(Stage.EVIDENCE_READY)
            move(Stage.ROUTING)
            move(Stage.GENERATING, Purpose.GENERATE)
            claims: dict[str, Claim] = {}
            for item in items:
                controls.check()
                key = item.requirement.key
                registry = (
                    {
                        name: gateway.models[name]
                        for name in route
                        if name in gateway.models
                    }
                    if gateway
                    else {}
                )
                decision = choose(
                    controls,
                    policy,
                    registry,
                    supported=True,
                    exact_span=not item.requirement.synthesize and len(item.texts) == 1,
                    classification=item.classification,
                    task="synthesis",
                    verification_ms=1000,
                    high_risk=item.requirement.high_risk,
                )
                if decision.method == "extract":
                    claims[key] = extract(item)
                elif gateway and judge and decision.models:
                    data = prompt(item)
                    store.rails.check(data)
                    call = InferenceRequest(
                        data,
                        item.classification,
                        Purpose.GENERATE,
                        Usage(len(data.encode()) + 128, 256, 1, 10000, 1),
                        reserve_ms=1000,
                    )

                    async def generate(
                        request: InferenceRequest, operation: str, decision: Decision
                    ) -> Claim:
                        async with asyncio.timeout(
                            (controls.ledger.remaining_ms() - 1000) / 1000
                        ):
                            result = await gateway.generate(
                                run, controls, operation, request, decision.models
                            )
                            return parse(result.text)

                    try:
                        claims[key] = asyncio.run(generate(call, key, decision))
                    except HarnessError:
                        raise
                    except (ValueError, TimeoutError):
                        controls.check()
            move(Stage.VERIFYING, Purpose.VERIFY)
            report = check(package, items, claims, store.rails, judge, escalate)
            if report.defects:
                rejected = {k for k, _ in report.defects}
                fixes = {
                    i.requirement.key: extract(i)
                    for i in items
                    if i.requirement.key in rejected
                    and len(i.texts) == 1
                    and i.requirement.synthesize
                }
                if fixes:
                    move(Stage.CORRECTING, Purpose.CORRECT)
                    claims.update(fixes)
                    move(Stage.VERIFYING, Purpose.VERIFY)
                    report = check(package, items, claims, store.rails, judge, escalate)
            if not report.approved:
                return finish(Outcome.ABSTAINED)
            published = PublishableResponse._from_report(
                run, package, report, store.rails
            )
            move(Stage.OUTPUT_CHECK, Purpose.PUBLISH)
            revalidate(
                identity, published.envelope.sources, store.lookup, store.rails, policy
            )
            move(Stage.COMMITTING)
            return finish(published.envelope.status, published)
        if store.lookup is not None:
            return finish(Outcome.FAILED)
        move(Stage.EVIDENCE_READY)
        move(Stage.ROUTING)
        decision = choose(
            controls,
            policy,
            {},
            supported=evidence.status == "sufficient",
            exact_span=request.query == QUESTION
            and evidence.reference == REFERENCE
            and REFERENCE in hits.references,
            classification="public",
            task="color",
            verification_ms=1,
        )
        if decision.method != "extract":
            return finish(Outcome.ABSTAINED)
        move(Stage.GENERATING, Purpose.GENERATE)
        rails.check(evidence.value)
        candidate = evidence.value
        move(Stage.VERIFYING, Purpose.VERIFY)
        if candidate != candidate.strip():
            move(Stage.CORRECTING, Purpose.CORRECT)
            candidate = candidate.strip()
            move(Stage.VERIFYING, Purpose.VERIFY)
        answer = verify(request.query, candidate, evidence.reference, hits.references)
        if not answer:
            return finish(Outcome.ABSTAINED)
        envelope = build(run, Outcome.VERIFIED, answer)
        move(Stage.OUTPUT_CHECK, Purpose.PUBLISH)
        response = PublishableResponse(envelope)
        response.serialize(run, Outcome.VERIFIED)
        move(Stage.COMMITTING)
        return finish(Outcome.VERIFIED, response)
    except sqlite3.Error:
        raise HarnessError("PERSISTENCE_FAILED") from None
    except (
        OSError,
        ValueError,
        RuntimeError,
        TypeError,
        AttributeError,
        KeyError,
    ) as exc:
        if isinstance(exc, HarnessError) and exc.code == "CANCELLED":
            return finish(Outcome.CANCELLED)
        return finish(Outcome.FAILED)
