from collections.abc import Callable, Mapping
from dataclasses import astuple, dataclass
from enum import StrEnum
from threading import Lock
from time import monotonic

from .contracts import HarnessError, require_text


class Purpose(StrEnum):
    RETRIEVE = "retrieve"
    ASSESS = "assess"
    GENERATE = "generate"
    CORRECT = "correct"
    VERIFY = "verify"
    PUBLISH = "publish"


@dataclass(frozen=True)
class Usage:
    inputs: int = 0
    outputs: int = 0
    calls: int = 0
    micro_usd: int = 0
    attempts: int = 0

    def __post_init__(self) -> None:
        if any(type(n) is not int or n < 0 for n in astuple(self)):
            raise HarnessError("INVALID_USAGE")

    def fits(self, limit: "Usage") -> bool:
        return all(a <= b for a, b in zip(astuple(self), astuple(limit), strict=True))

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(
            *(a + b for a, b in zip(astuple(self), astuple(other), strict=True))
        )


@dataclass
class Entry:
    purpose: Purpose
    estimate: Usage
    actual: Usage | None = None
    released: bool = False


DEFAULT_TOTAL = Usage(8192, 2048, 8, 100000, 20)


class Ledger:
    """One synchronous run. Outstanding reservations count at their full estimate."""

    def __init__(
        self,
        deadline_ms: int,
        clock: Callable[[], int],
        total: Usage = DEFAULT_TOTAL,
        protected: Mapping[Purpose, Usage] | None = None,
        limits: Mapping[Purpose, Usage] | None = None,
        journal: Callable[[str, Entry], None] | None = None,
    ):
        self.deadline_ms = deadline_ms
        self.clock = clock
        self._end = monotonic() + max(0, deadline_ms - clock()) / 1000
        self._journal = journal
        self.total = total
        self._protected = (
            dict(protected)
            if protected is not None
            else {
                Purpose.VERIFY: Usage(1024, 128, 1, 10000, 1),
                Purpose.PUBLISH: Usage(attempts=1),
            }
        )
        self._limits = {
            Purpose.RETRIEVE: Usage(8192, 2048, 8, 100000, 3),
            Purpose.CORRECT: Usage(8192, 2048, 8, 100000, 1),
        }
        self._limits.update(limits or {})
        self._entries: dict[str, Entry] = {}
        self._lock = Lock()

    def remaining_ms(self) -> int:
        return max(
            0,
            min(
                self.deadline_ms - self.clock(), round((self._end - monotonic()) * 1000)
            ),
        )

    def _used(self, purpose: Purpose | None) -> Usage:
        return sum(
            (
                e.actual or e.estimate
                for e in self._entries.values()
                if not e.released and (purpose is None or e.purpose == purpose)
            ),
            Usage(),
        )

    def used(self, purpose: Purpose | None = None) -> Usage:
        with self._lock:
            return self._used(purpose)

    def reserve(self, key: str, purpose: Purpose, estimate: Usage) -> bool:
        require_text(key)
        with self._lock:
            if key in self._entries:
                old = self._entries[key]
                if (old.purpose, old.estimate) != (purpose, estimate):
                    raise HarnessError("RESERVATION_CONFLICT")
                return False
            if not self.remaining_ms():
                raise HarnessError("EXPIRED")
            if not isinstance(purpose, Purpose) or not (
                self._used(purpose) + estimate
            ).fits(self._limits.get(purpose, self.total)):
                raise HarnessError("PURPOSE_LIMIT")
            required = self._used(None) + estimate
            for owner, floor in self._protected.items():
                spent = self._used(owner)
                if owner == purpose:
                    spent += estimate
                required += Usage(
                    *(
                        max(0, a - b)
                        for a, b in zip(astuple(floor), astuple(spent), strict=True)
                    )
                )
            if not required.fits(self.total):
                raise HarnessError("BUDGET_EXHAUSTED")
            entry = Entry(purpose, estimate)
            if self._journal:
                self._journal(key, entry)
            self._entries[key] = entry
            return True

    def commit(self, key: str, actual: Usage) -> None:
        with self._lock:
            entry = self._entries.get(key)
            if (
                not entry
                or entry.released
                or (entry.actual is not None and entry.actual != actual)
            ):
                raise HarnessError("INVALID_COMMIT")
            entry.actual = actual
            if self._journal:
                self._journal(key, entry)
            if not actual.fits(entry.estimate):
                raise HarnessError("OVER_ESTIMATE")

    def release(self, key: str) -> None:
        with self._lock:
            entry = self._entries.get(key)
            if not entry or entry.actual is not None:
                raise HarnessError("INVALID_RELEASE")
            entry.released = True
            if self._journal:
                self._journal(key, entry)
