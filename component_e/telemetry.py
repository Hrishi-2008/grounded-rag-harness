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
    queue_ms: float | None = None
    actual: Usage | None = None
    cached_inputs: int | None = None
    ttft_ms: float | None = None
    tpot_ms: float | None = None
    tokens_per_second: float | None = None
    error_code: str | None = None
    error_stage: str | None = None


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
