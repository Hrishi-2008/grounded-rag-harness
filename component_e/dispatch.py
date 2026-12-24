"""Bound local waits even when an upstream ignores its deadline."""

from collections.abc import Callable
from concurrent.futures import Future
from threading import BoundedSemaphore, Thread
from time import monotonic
from typing import TypeVar

from .contracts import HarnessError
from .controls import Controls

T = TypeVar("T")
_slots = BoundedSemaphore(16)


def bounded(fn: Callable[[], T], controls: Controls | None, limit_ms: int = 5000) -> T:
    if controls:
        controls.check()
    if not _slots.acquire(blocking=False):
        raise HarnessError("UPSTREAM_BUSY")
    result: Future[T] = Future()

    def invoke() -> None:
        try:
            result.set_result(fn())
        except Exception as exc:  # noqa: BLE001 - transfer adapter exceptions to the caller
            result.set_exception(exc)
        finally:
            _slots.release()

    end = (
        monotonic()
        + (min(limit_ms, controls.ledger.remaining_ms()) if controls else limit_ms)
        / 1000
    )
    Thread(target=invoke, daemon=True).start()
    while not result.done():
        if controls:
            controls.check()
        remaining = end - monotonic()
        if remaining <= 0:
            raise HarnessError("STAGE_TIMEOUT")
        try:
            result.result(timeout=min(0.02, remaining))
        except TimeoutError:
            continue
    return result.result()
