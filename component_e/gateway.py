import asyncio
from dataclasses import dataclass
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


@dataclass(frozen=True)
class Generation:
    text: str
    usage: Usage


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
        self.slots = asyncio.Semaphore(concurrency)
        self.sink = sink

    async def generate(
        self,
        run: Run,
        controls: Controls,
        key: str,
        request: InferenceRequest,
        route: tuple[str, ...],
    ) -> Generation:
        require_text(key, request.prompt)
        DEFAULT_RAILS.check(request.prompt)
        if (
            request.estimate.calls != 1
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
            op = f"inference:{key}:{index}"
            started = monotonic()
            reason = "CANCELLED"
            try:
                async with asyncio.timeout(
                    min(model.timeout_ms, ledger.remaining_ms()) / 1000
                ):
                    async with self.slots:
                        controls.check()
                        if not ledger.reserve(op, request.purpose, request.estimate):
                            raise ProviderError("DUPLICATE_OPERATION")
                        try:
                            result = await model.adapter.generate(
                                request, min(model.timeout_ms, ledger.remaining_ms())
                            )
                        except RateLimited:
                            ledger.commit(op, Usage(calls=1, attempts=1))
                            reason = "RATE_LIMITED"
                            continue
                        except (OSError, RuntimeError, ProviderError) as exc:
                            reason = (
                                "TIMEOUT"
                                if isinstance(exc, TimeoutError)
                                else "PROVIDER_ERROR"
                            )
                            continue
                        if result.usage.calls != 1 or result.usage.attempts != 1:
                            raise ProviderError("INVALID_USAGE")
                        ledger.commit(op, result.usage)
                        controls.check()
                        DEFAULT_RAILS.check(result.text)
                        reason = "COMPLETED"
                        return result
            except HarnessError as exc:
                reason = "CANCELLED" if exc.code == "CANCELLED" else "REJECTED"
                raise
            except TimeoutError:
                reason = "TIMEOUT"
            finally:
                emit(
                    self.sink,
                    Observation(
                        run,
                        (monotonic() - started) * 1000,
                        ledger.used(),
                        index + 1,
                        name,
                        reason,
                    ),
                )
        raise ProviderError(reason)
