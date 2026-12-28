import asyncio
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from threading import BoundedSemaphore, Lock
from time import monotonic
from typing import Protocol

from .budget import Purpose, Usage
from .contracts import HarnessError, Run, require_text
from .controls import Controls, Policy
from .rails import DEFAULT_RAILS
from .telemetry import Observation, Sink, emit, log_event


@dataclass(frozen=True)
class InferenceRequest:
    prompt: str
    classification: str
    purpose: Purpose
    estimate: Usage
    reserve_ms: int = 0
    evidence_prompt: bool = False
    classes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Generation:
    text: str
    usage: Usage
    cached_inputs: int | None = None
    first_token_ms: float | None = None
    last_token_ms: float | None = None


class ProviderError(HarnessError):
    pass


class RateLimited(ProviderError):
    """Provider rejected the call before any billable work."""


class Provider(Protocol):
    async def generate(
        self, request: InferenceRequest, timeout_ms: int
    ) -> Generation: ...


@dataclass(frozen=True)
class Model:
    provider: str
    adapter: Provider
    timeout_ms: int
    requests_per_minute: int = 60
    method: str = "generate"
    tasks: frozenset[str] = frozenset({"synthesis"})
    high_risk: bool = False
    region: str = ""
    retention: str = ""


class Gateway:
    def __init__(
        self,
        models: dict[str, Model],
        policy: Policy,
        concurrency: int = 4,
        sink: Sink = log_event,
    ):
        if concurrency < 1:
            raise HarnessError("INVALID_CONCURRENCY")
        self.models = dict(models)
        self.policy = policy
        self.slots = BoundedSemaphore(concurrency)
        self._rate_lock = Lock()
        self.sink = sink
        self._starts: dict[str, deque[float]] = {}

    def _allow(self, name: str, model: Model) -> bool:
        starts = self._starts.setdefault(name, deque())
        now = monotonic()
        while starts and starts[0] <= now - 60:
            starts.popleft()
        return len(starts) < model.requests_per_minute

    async def generate(
        self,
        run: Run,
        controls: Controls,
        key: str,
        request: InferenceRequest,
        route: tuple[str, ...],
        refresh: Callable[[], None] | None = None,
    ) -> Generation:
        require_text(key, request.prompt)
        if request.evidence_prompt:
            DEFAULT_RAILS.evidence(request.prompt)
        else:
            DEFAULT_RAILS.check(request.prompt)
        if (
            type(request.reserve_ms) is not int
            or request.reserve_ms < 0
            or request.estimate.calls != 1
            or request.estimate.attempts != 1
            or not route
            or len(route) > 2
        ):
            raise ProviderError("INVALID_REQUEST")
        ledger = controls.ledger
        for index, name in enumerate(route):
            controls.check()
            model = self.models.get(name)
            if not model or model.timeout_ms <= 0:
                raise ProviderError("UNKNOWN_MODEL")
            self.policy.authorize(
                request.purpose, request.classification, model.provider
            )
            if not all(
                self.policy.permits(model.provider, c, model.region, model.retention)
                for c in (request.classification, *request.classes)
            ):
                raise ProviderError("DENIED")
            op = f"inference:{key}:{index}"
            usable = ledger.remaining_ms() - request.reserve_ms
            if usable <= 0:
                raise ProviderError("DEADLINE_RESERVE")
            started = monotonic()
            queued: float | None = None
            reported: Generation | None = None
            reason = "CANCELLED"
            try:
                async with asyncio.timeout(min(model.timeout_ms, usable) / 1000):
                    # execute() may use a different event loop in each worker.
                    if not self.slots.acquire(blocking=False):
                        reason = "LOCAL_BUSY"
                        continue
                    try:
                        queued = (monotonic() - started) * 1000
                        controls.check()
                        if request.evidence_prompt:
                            if refresh is None:
                                raise ProviderError("MISSING_AUTHORIZATION")
                            refresh()
                            controls.check()
                            if ledger.remaining_ms() <= request.reserve_ms:
                                raise ProviderError("DEADLINE_RESERVE")
                        with self._rate_lock:
                            if not self._allow(name, model):
                                reason = "LOCAL_RATE_LIMIT"
                                continue
                            if not ledger.reserve(
                                op, request.purpose, request.estimate
                            ):
                                raise ProviderError("DUPLICATE_OPERATION")
                            self._starts[name].append(monotonic())
                        usable = ledger.remaining_ms() - request.reserve_ms
                        if usable <= 0:
                            ledger.commit(op, Usage())
                            raise ProviderError("DEADLINE_RESERVE")
                        try:
                            task = asyncio.ensure_future(
                                model.adapter.generate(
                                    request, min(model.timeout_ms, usable)
                                )
                            )
                            try:
                                while not task.done():
                                    await asyncio.wait({task}, timeout=0.025)
                                    if not task.done():
                                        controls.check()
                                result = task.result()
                            except BaseException:
                                if not task.done():
                                    task.cancel()
                                    await asyncio.gather(task, return_exceptions=True)
                                elif not task.cancelled():
                                    # If timeout/cancellation fired on the same tick that the
                                    # task completed with a ProviderError (including RateLimited),
                                    # retrieve and propagate it instead of leaking an unretrieved
                                    # task exception and misclassifying it as TIMEOUT.
                                    exc = task.exception()
                                    if isinstance(exc, ProviderError):
                                        raise exc from None
                                raise
                        except RateLimited:
                            ledger.commit(op, Usage(calls=1, attempts=1))
                            reason = "RATE_LIMITED"
                            continue
                        except OSError as exc:
                            reason = (
                                "TIMEOUT"
                                if isinstance(exc, TimeoutError)
                                else "PROVIDER_ERROR"
                            )
                            continue
                        if result.usage.calls != 1 or result.usage.attempts != 1:
                            raise ProviderError("INVALID_USAGE")
                        reported = result
                        ledger.commit(op, result.usage)
                        controls.check()
                        DEFAULT_RAILS.check(result.text)
                        reason = "COMPLETED"
                        return result
                    finally:
                        self.slots.release()
            except HarnessError as exc:
                reason = "CANCELLED" if exc.code == "CANCELLED" else "REJECTED"
                raise
            except TimeoutError:
                reason = "TIMEOUT"
            finally:
                elapsed = (monotonic() - started) * 1000
                first = reported.first_token_ms if reported else None
                last = reported.last_token_ms if reported else None
                count = reported.usage.outputs if reported else 0
                emit(
                    self.sink,
                    Observation(
                        run,
                        elapsed,
                        ledger.used(),
                        index + 1,
                        name,
                        reason,
                        queue_ms=queued,
                        actual=reported.usage if reported else None,
                        cached_inputs=reported.cached_inputs if reported else None,
                        ttft_ms=first,
                        tpot_ms=(last - first) / (count - 1)
                        if first is not None and last is not None and count > 1
                        else None,
                        tokens_per_second=count * 1000 / elapsed
                        if reported and elapsed > 0
                        else None,
                    ),
                )
        raise ProviderError(reason)
