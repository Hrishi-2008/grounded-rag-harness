from collections.abc import Callable
from dataclasses import dataclass
from threading import Event
from time import time

from .budget import Ledger, Purpose, Usage
from .contracts import HarnessError, Identity


@dataclass(frozen=True)
class Controls:
    ledger: Ledger
    cancelled: Event

    def check(self) -> None:
        if self.cancelled.is_set():
            raise HarnessError("CANCELLED")
        if self.ledger.remaining_ms() == 0:
            raise HarnessError("EXPIRED")

    def charge(self, key: str, purpose: Purpose) -> None:
        self.check()
        amount = Usage(attempts=1)
        if not self.ledger.reserve(key, purpose, amount):
            raise HarnessError("DUPLICATE_OPERATION")
        self.ledger.commit(key, amount)


@dataclass(frozen=True)
class Policy:
    operations: frozenset[Purpose] = frozenset(Purpose)
    providers: frozenset[str] = frozenset()
    classifications: frozenset[str] = frozenset({"public"})

    revision: str | None = None
    require_snapshot: bool = False

    def snapshot(
        self,
        policy_version: str | None,
        revision: str | None,
        principal: str | None,
        expires: float | None,
    ) -> None:
        if self.revision is not None and self.revision != policy_version:
            raise HarnessError("POLICY_CHANGED")
        if self.require_snapshot and not (
            self.revision
            and self.revision.strip()
            and revision
            and revision.strip()
            and principal
            and principal.strip()
            and expires
            and time() < expires < float("inf")
        ):
            raise HarnessError("AUTHORIZATION_CHANGED")

    processing: frozenset[tuple[str, str, str, str]] = frozenset()
    class_order: tuple[str, ...] = ("public", "internal", "confidential", "restricted")

    def permits(
        self, provider: str, classification: str, region: str, retention: str
    ) -> bool:
        return (
            provider in self.providers
            and classification in self.classifications
            and (
                (
                    classification == "public"
                    and not self.processing
                    and not self.require_snapshot
                )
                or (
                    bool(region and retention)
                    and (provider, classification, region, retention) in self.processing
                )
            )
        )

    def authorize(
        self, purpose: Purpose, classification: str, provider: str | None = None
    ) -> None:
        if (
            purpose not in self.operations
            or classification not in self.classifications
            or (provider is not None and provider not in self.providers)
        ):
            raise HarnessError("DENIED")


@dataclass(frozen=True)
class Tool:
    tenant: str
    subjects: frozenset[str]
    classification: str
    purpose: Purpose
    validate: Callable[[dict[str, str]], bool]
    invoke: Callable[[dict[str, str]], str]


def call_tool(
    registry: dict[tuple[str, str], Tool],
    name: str,
    operation: str,
    args: dict[str, str],
    identity: Identity,
    policy: Policy,
    controls: Controls,
    key: str,
) -> str:
    tool = registry.get((name, operation))
    if (
        not tool
        or identity.tenant_id != tool.tenant
        or not identity.subjects.intersection(tool.subjects)
    ):
        raise HarnessError("DENIED")
    policy.authorize(tool.purpose, tool.classification)
    if not isinstance(args, dict) or any(
        not isinstance(k, str)
        or not isinstance(v, str)
        or k.casefold()
        in {
            "user_id",
            "tenant",
            "tenant_id",
            "subjects",
            "roles",
            "permissions",
            "identity",
        }
        for k, v in args.items()
    ):
        raise HarnessError("INVALID_ARGUMENTS")
    payload = dict(args)
    if not tool.validate(payload):
        raise HarnessError("INVALID_ARGUMENTS")
    controls.charge(key, tool.purpose)
    return tool.invoke(payload)
