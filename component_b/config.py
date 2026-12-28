"""Component B settings that affect ingestion."""

from dataclasses import dataclass


@dataclass(frozen=True)
class AdapterConfig:
    # A normally holds `partial` records back. Set True only if the team decides B should index
    # them (pages that failed are simply absent).
    accept_partial: bool = False
    # Groups that exist today, as "group:<name>". None = unknown (no check). With a set, an ACL
    # naming any other group is still accepted (groups may be created later) but gets the flag
    # `acl_unknown_group:<group>` and a warning in the log.
    known_groups: frozenset[str] | None = None


DEFAULT_ADAPTER_CONFIG = AdapterConfig()
