"""Route a supported requirement before spending inference capacity."""

from dataclasses import dataclass
from typing import Literal

from .budget import Purpose
from .controls import Controls, Policy
from .gateway import Model


@dataclass(frozen=True)
class Decision:
    method: Literal["extract", "specialized", "generate", "abstain"]
    models: tuple[str, ...] = ()


def choose(
    controls: Controls,
    policy: Policy,
    registry: dict[str, Model],
    *,
    supported: bool,
    exact_span: bool,
    classification: str,
    task: str,
    verification_ms: int,
    high_risk: bool = False,
    classes: tuple[str, ...] = (),
) -> Decision:
    controls.check()
    policy.authorize(Purpose.GENERATE, classification)
    if not supported or verification_ms < 1:
        return Decision("abstain")
    if exact_span:
        return Decision("extract")
    if controls.ledger.remaining_ms() <= verification_ms:
        return Decision("abstain")
    for method in ("specialized", "generate"):
        matches = tuple(
            name
            for name, model in registry.items()
            if model.method == method
            and task in model.tasks
            and all(
                policy.permits(model.provider, c, model.region, model.retention)
                for c in (classification, *classes)
            )
            and (not high_risk or model.high_risk)
            and model.timeout_ms > 0
            and model.requests_per_minute > 0
        )
        if matches:
            return Decision(
                "specialized" if method == "specialized" else "generate", matches[:2]
            )
    return Decision("abstain")
