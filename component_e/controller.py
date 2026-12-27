import asyncio
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from threading import Event
from time import monotonic
from typing import Literal, Protocol

from .budget import Ledger, Purpose, Usage
from .contracts import Context, HarnessError, Identity, Outcome, Request, Run, Stage
from .controls import Controls, Policy
from .dispatch import bounded
from .gateway import Gateway, InferenceRequest
from .grounding import (
    Claim,
    Judge,
    Package,
    Relevance,
    check,
    extract,
    parse,
    prepare,
    prompt,
)
from .publication import (
    PublishableResponse,
    revalidate,
)
from .rails import DEFAULT_RAILS, Rails
from .routing import Decision, choose
from .sources import Citation, batch, resolve
from .store import Store
from .telemetry import Observation, Sink, emit, log_event


@dataclass(frozen=True)
class Retrieval:
    status: Literal["completed", "empty", "exhausted", "error"]
    references: tuple[str, ...] = ()
    upstream: object | None = None
    error_code: str | None = None
    retryable: bool = False
    reference_keys: tuple[tuple[str, str, str], ...] = ()


@dataclass(frozen=True)
class Assessment:
    status: Literal["sufficient", "insufficient", "error"]
    reference: str = ""
    value: str = ""
    missing: tuple[str, ...] = ()
    package: Package | None = None
    error_code: str | None = None
    error_stage: str | None = None
    retryable: bool = False


class Retriever(Protocol):
    def retrieve(self, context: Context) -> Retrieval: ...


class Assessor(Protocol):
    def assess(self, context: Context, hits: Retrieval) -> Assessment: ...


DEFAULT_POLICY = Policy()


def safe_retrieval_code(code: object) -> str:
    if type(code) is str and code in (
        "backend_timeout",
        "backend_failure",
        "invalid_query",
        "invalid_budget",
        "missing_identity",
    ):
        return code
    return "unknown"


async def _generate(
    gateway: Gateway,
    run: Run,
    controls: Controls,
    request: InferenceRequest,
    operation: str,
    decision: Decision,
    refresh: Callable[[], None],
) -> Claim:
    result = await gateway.generate(
        run, controls, operation, request, decision.models, refresh
    )
    return parse(result.text)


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
    repack: Callable[[Context, Retrieval, Package, int], Package] | None = None,
    judge: Judge | None = None,
    escalate: Judge | None = None,
    relevant: Relevance | None = None,
) -> Run:
    if policy.require_snapshot:
        from .assessment import MappedAssessor

        if not isinstance(d, MappedAssessor) or not relevant or not judge or repack:
            raise HarnessError("MISSING_EVIDENCE_MAP")
    if (store.policy.require_snapshot or policy.require_snapshot) and (
        store.policy != policy
        or store.rails is not rails
        or (gateway is not None and gateway.policy != policy)
    ):
        raise HarnessError("POLICY_MISMATCH")
    try:
        context, created = store.admit(identity, request)
    except sqlite3.Error:
        raise HarnessError("PERSISTENCE_FAILED") from None
    run = context.run
    if not created:
        if not run.outcome and store.clock() >= run.deadline_ms:
            store.recover()
            return store.history(run.run_id)[-1]
        emit(sink, Observation(run, 0, Usage(), reason="IDEMPOTENT_REUSE"))
        return run
    controls = Controls(
        Ledger(
            run.deadline_ms,
            store.clock,
            journal=lambda key, entry: store.account(run.run_id, key, entry),
        ),
        cancellation or Event(),
    )
    context = replace(context, controls=controls)

    started = monotonic()

    def record(
        reason: str | None = None,
        *,
        error_code: str | None = None,
        error_stage: str | None = None,
    ) -> None:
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
                evidence=tuple(ref.digest for ref in published.envelope.sources)
                if run.stage == Stage.OUTPUT_CHECK
                else (),
                error_code=error_code,
                error_stage=error_stage,
            ),
        )
        started = now

    def refresh(refs: tuple[Citation, ...], purpose: Purpose) -> None:
        if store.lookup is None:
            raise HarnessError("SOURCE_UNAVAILABLE")
        rows = batch(identity, refs, store.lookup, controls)
        for ref in refs:
            source = resolve(identity, ref, store.lookup, store.rails, controls, rows)
            policy.snapshot(
                source.policy_version,
                source.authorization_revision,
                source.principal,
                source.expires_at,
            )
            policy.authorize(purpose, source.classification)
            store.policy.authorize(Purpose.PUBLISH, source.classification)

    def move(stage: Stage, purpose: Purpose | None = None) -> None:
        nonlocal run
        controls.check()
        key = f"{stage}:{run.version}"
        if purpose:
            if purpose not in policy.operations:
                raise HarnessError("DENIED")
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
        record(outcome.name)
        return run

    try:
        if dialog_allowed is not True:
            return finish(Outcome.ABSTAINED)
        store.rails.check(request.query)
        if rails is not store.rails:
            rails.check(request.query)
        seen: set[str] = set()
        seen_keys: set[tuple[str, str, str]] = set()
        calls = 0
        for attempt in range(1, 4):
            move(Stage.RETRIEVING, Purpose.RETRIEVE)
            context = replace(
                context, run=run, attempt=attempt, seen=tuple(sorted(seen))
            )
            # A transport retry repeats the same search, never a refinement.
            for retry in range(2):
                calls += 1
                hits = bounded(partial(c.retrieve, context), controls)
                controls.check()
                if hits.status != "error":
                    break
                code = safe_retrieval_code(hits.error_code)
                record("RETRIEVAL_" + code.upper())
                if (
                    retry
                    or calls >= 3
                    or hits.retryable is not True
                    or code not in ("backend_failure", "backend_timeout")
                    or hits.references
                    or controls.ledger.remaining_ms() <= 100
                ):
                    return finish(Outcome.FAILED)
                controls.charge(f"retrieve-retry:{run.version}", Purpose.RETRIEVE)
                record("RETRIEVAL_RETRY")
            if hits.status in ("empty", "exhausted"):
                record(
                    "RETRIEVAL_EMPTY"
                    if hits.status == "empty"
                    else "RETRIEVAL_EXHAUSTED"
                )
                return finish(Outcome.ABSTAINED)
            if hits.status != "completed":
                return finish(Outcome.FAILED)
            if len(hits.references) > 128 or (
                (
                    len(hits.reference_keys) != len(hits.references)
                    or len(set(hits.reference_keys)) != len(hits.reference_keys)
                )
                if hits.reference_keys
                else len(set(hits.references)) != len(hits.references)
            ):
                raise HarnessError("INVALID_REFERENCES")
            if hits.reference_keys:
                if not set(hits.reference_keys).difference(seen_keys):
                    record("NO_NEW_EVIDENCE")
                    return finish(Outcome.ABSTAINED)
            elif not set(hits.references).difference(seen):
                record("NO_NEW_EVIDENCE")
                return finish(Outcome.ABSTAINED)
            for ref in hits.references:
                rails.check(ref)
            seen.update(hits.references)
            if hits.reference_keys:
                seen_keys.update(hits.reference_keys)
            move(Stage.ASSESSING, Purpose.ASSESS)
            evidence = bounded(
                partial(d.assess, replace(context, run=run), hits), controls
            )
            controls.check()
            if evidence.status == "sufficient":
                break
            if evidence.status != "insufficient":
                if evidence.status == "error":
                    record(
                        "ASSESSMENT_RETRYABLE_ERROR"
                        if evidence.retryable
                        else "ASSESSMENT_ERROR",
                        error_code=evidence.error_code,
                        error_stage=evidence.error_stage,
                    )
                return finish(Outcome.FAILED)
            if not evidence.missing or calls >= 3:
                return finish(Outcome.ABSTAINED)
            if len(evidence.missing) > 32:
                raise HarnessError("INVALID_GAPS")
            for gap in evidence.missing:
                rails.check(gap)
            context = replace(context, missing=evidence.missing)
            move(Stage.REFINING)
        if evidence.package is not None:
            package = evidence.package
            if store.lookup is None:
                return finish(Outcome.FAILED)
            items = prepare(
                package,
                hits.references,
                identity,
                store.lookup,
                store.rails,
                policy,
                record,
                controls,
            )
            supported_count = sum(r.status == "supported" for r in package.requirements)
            if repack and len(items) < supported_count:
                controls.charge("repack", Purpose.ASSESS)
                revised = bounded(
                    partial(repack, replace(context, run=run), hits, package, 4096),
                    controls,
                )
                if revised.revision == package.revision or tuple(
                    replace(r, citations=()) for r in revised.requirements
                ) != tuple(replace(r, citations=()) for r in package.requirements):
                    raise HarnessError("INVALID_REPACK")
                package = revised
                items = prepare(
                    package,
                    hits.references,
                    identity,
                    store.lookup,
                    store.rails,
                    policy,
                    controls=controls,
                )
            if len(items) < supported_count:
                record("EVIDENCE_WITHHELD")
            if not items:
                if any(r.status == "ambiguous" for r in package.requirements):
                    return finish(Outcome.CLARIFICATION_REQUIRED)
                return finish(Outcome.ABSTAINED)
            move(Stage.EVIDENCE_READY)
            move(Stage.ROUTING)
            move(Stage.GENERATING, Purpose.GENERATE)
            claims: dict[str, Claim] = {}
            plans: dict[str, Decision] = {}
            registry = (
                {name: gateway.models[name] for name in route if name in gateway.models}
                if gateway
                else {}
            )
            for item in items:
                controls.check()
                for classification in item.classes:
                    policy.authorize(Purpose.GENERATE, classification)
                key = item.requirement.key
                decision = choose(
                    controls,
                    policy,
                    registry,
                    supported=True,
                    exact_span=bool(item.rendering)
                    or (not item.requirement.synthesize and len(item.texts) == 1),
                    classification=item.classification,
                    task="synthesis",
                    verification_ms=1000,
                    high_risk=item.requirement.high_risk,
                    classes=item.classes,
                )
                if (
                    decision.method == "abstain"
                    and registry
                    and not any(
                        all(
                            policy.permits(m.provider, c, m.region, m.retention)
                            for c in item.classes
                        )
                        for m in registry.values()
                    )
                ):
                    record("PROVIDER_DENIED")
                record("ROUTE_" + decision.method.upper())
                if decision.method == "extract":
                    claims[key] = extract(item)
                elif gateway and judge and decision.models:
                    plans[key] = decision
                    data = prompt(item, request.query)
                    store.rails.evidence(data)
                    call = InferenceRequest(
                        data,
                        item.classification,
                        Purpose.GENERATE,
                        Usage(len(data.encode()) + 128, 256, 1, 10000, 1),
                        reserve_ms=1000,
                        evidence_prompt=True,
                        classes=item.classes,
                    )

                    try:
                        claims[key] = asyncio.run(
                            _generate(
                                gateway,
                                run,
                                controls,
                                call,
                                key,
                                decision,
                                partial(
                                    refresh,
                                    item.requirement.citations,
                                    Purpose.GENERATE,
                                ),
                            )
                        )
                    except HarnessError:
                        raise
                    except (ValueError, TimeoutError):
                        controls.check()
            move(Stage.VERIFYING, Purpose.VERIFY)
            for item in items:
                if item.requirement.key in plans or item.requirement.high_risk:
                    refresh(item.requirement.citations, Purpose.VERIFY)
            report = check(
                package,
                items,
                claims,
                store.rails,
                judge,
                escalate,
                request.query,
                relevant,
            )
            if report.defects:
                for _, reason in report.defects:
                    record("VERIFY_" + reason)
                rejected = {
                    k
                    for k, reason in report.defects
                    if reason
                    not in (
                        "IRRELEVANT",
                        "CONFLICT",
                        "DEPENDENCY",
                        "PROTECTED_CONTEXT",
                        "ESCALATION_REQUIRED",
                    )
                }
                fixes = {
                    i.requirement.key: extract(i)
                    for i in items
                    if i.requirement.key in rejected
                    and len(i.texts) == 1
                    and i.requirement.synthesize
                }
                target = next(
                    (
                        i
                        for i in items
                        if i.requirement.key in rejected
                        and i.requirement.key in plans
                        and len(i.texts) > 1
                        and escalate is not None
                    ),
                    None,
                )
                if fixes or (target and controls.ledger.remaining_ms() > 1000):
                    move(Stage.CORRECTING, Purpose.CORRECT)
                    if target and gateway and controls.ledger.remaining_ms() > 1000:
                        key = target.requirement.key
                        data = (
                            prompt(target, request.query)
                            + "\nRepair only this requirement. Previous defect: "
                            + dict(report.defects)[key]
                        )
                        store.rails.evidence(data)
                        repair = InferenceRequest(
                            data,
                            target.classification,
                            Purpose.CORRECT,
                            Usage(len(data.encode()) + 128, 256, 1, 10000, 1),
                            reserve_ms=1000,
                            evidence_prompt=True,
                            classes=target.classes,
                        )
                        try:
                            fixes[key] = asyncio.run(
                                _generate(
                                    gateway,
                                    run,
                                    controls,
                                    repair,
                                    "repair:" + key,
                                    plans[key],
                                    partial(
                                        refresh,
                                        target.requirement.citations,
                                        Purpose.CORRECT,
                                    ),
                                )
                            )
                        except HarnessError:
                            raise
                        except (ValueError, TimeoutError):
                            controls.check()
                    claims.update(fixes)
                    move(Stage.VERIFYING, Purpose.VERIFY)
                    for item in items:
                        if item.requirement.key in fixes:
                            refresh(item.requirement.citations, Purpose.VERIFY)
                    report = check(
                        package,
                        items,
                        claims,
                        store.rails,
                        judge,
                        escalate,
                        request.query,
                        relevant,
                    )
                    record(
                        "REPAIR_ACCEPTED"
                        if any(c.key in fixes for c in report.approved)
                        else "REPAIR_REJECTED"
                    )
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
        return finish(Outcome.ABSTAINED)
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
        if isinstance(exc, HarnessError):
            record(
                exc.code
                if exc.code
                in {
                    "INVALID_RETRIEVAL",
                    "INVALID_REFERENCES",
                    "INVALID_ASSESSMENT",
                    "MISSING_EVIDENCE_MAP",
                    "INVALID_EVIDENCE_MAP",
                    "STALE_ASSESSMENT",
                    "ASSESSMENT_CITATIONS",
                    "INVALID_LOCATION",
                    "INVALID_OFFSET",
                    "STALE_REPRESENTATION",
                    "AMBIGUOUS_CELL",
                    "AUTHORIZATION_CHANGED",
                    "AUTHORIZATION_EXPIRED",
                    "POLICY_CHANGED",
                    "UNSAFE_RENDER",
                    "CLASSIFICATION_DENIED",
                    "PROVIDER_DENIED",
                    "DENIED",
                    "SOURCE_UNAVAILABLE",
                    "INVALID_REFERENCE",
                    "UNSAFE_EVIDENCE",
                    "PRIVATE_EVIDENCE",
                    "EXPIRED",
                    "CANCELLED",
                }
                else "CONTROL_FAILURE"
            )
        if isinstance(exc, HarnessError) and exc.code == "CANCELLED":
            return finish(Outcome.CANCELLED)
        return finish(Outcome.FAILED)
