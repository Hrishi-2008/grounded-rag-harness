import logging
from dataclasses import asdict, dataclass
from typing import Protocol

from .budget import Usage
from .contracts import Run


@dataclass(frozen=True)
class Observation:
    run: Run
    elapsed_ms: float
    usage: Usage
    iteration: int = 1
    model: str | None = None
    reason: str | None = None
    evidence: tuple[str, ...] = ()


class Sink(Protocol):
    def __call__(self, event: Observation, /) -> None: ...


def log_event(event: Observation) -> None:
    logging.getLogger("component_e").info(
        "execution", extra={"execution": asdict(event)}
    )


def emit(sink: Sink, event: Observation) -> None:
    try:
        sink(event)
    except Exception:  # noqa: BLE001 - telemetry must not change a committed outcome
        logging.getLogger("component_e").warning("Telemetry unavailable")
