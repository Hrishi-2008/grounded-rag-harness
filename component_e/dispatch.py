"""Bound local waits even when an upstream ignores its deadline."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore
from time import monotonic
from typing import TypeVar

from .contracts import HarnessError
from .controls import Controls

T = TypeVar("T")
_slots = BoundedSemaphore(16)
_pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix="component-e")


def bounded(fn: Callable[[], T], controls: Controls | None, limit_ms: int = 5000) -> T:
    if controls:
        controls.check()
    if not _slots.acquire(blocking=False):
        raise HarnessError("UPSTREAM_BUSY")
    try:
        result = _pool.submit(fn)
    except RuntimeError:
        _slots.release()
        raise HarnessError("UPSTREAM_BUSY") from None
    # A caller timeout does not release a still-running worker.
    result.add_done_callback(lambda _: _slots.release())
    end = (
        monotonic()
        + (min(limit_ms, controls.ledger.remaining_ms()) if controls else limit_ms)
        / 1000
    )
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
