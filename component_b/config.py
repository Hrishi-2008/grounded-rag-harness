"""Component B settings that affect ingestion."""

from dataclasses import dataclass


@dataclass(frozen=True)
class AdapterConfig:
    # A normally holds `partial` records back. Set True only if the team decides B should index
    # them (pages that failed are simply absent).
    accept_partial: bool = False


DEFAULT_ADAPTER_CONFIG = AdapterConfig()
