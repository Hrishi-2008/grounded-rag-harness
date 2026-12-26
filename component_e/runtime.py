"""Authenticated platforms can inject their own C/D adapters into execute."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from time import time

from .assessment import MappedAssessor
from .contracts import Config, HarnessError, Identity, Request
from .controller import Retriever, execute
from .controls import Policy
from .entailment import Entailment
from .gateway import Gateway, Model
from .grounding import Judge, Relevance
from .integrations import dialog, privacy, telemetry
from .live import provider
from .rails import Rails
from .scenarios import Scenario
from .sources import BatchRegistry, Resolver, Source
from .store import Store
from .telemetry import Sink

QUESTION = "How many days do staff receive after probation?"


class Runtime:
    def __init__(self, path: Path, model: Path, credentials: Path):
        self.policy = Policy(providers=frozenset({"google"}))
        self.judge = Entailment(model)
        self.rails = privacy()
        self.allow = dialog()
        self.sink = telemetry()
        self.case = Scenario("live")
        self.store = Store(
            Config(path, 50000),
            lookup=self.case.lookup,
            rails=self.rails,
            policy=self.policy,
        )
        self.store.recover()
        self.gateway = Gateway(
            {"gemini-3.1-flash-lite": provider(credentials)},
            self.policy,
            sink=self.sink,
        )

    def ready(self) -> bool:
        with self.store._transaction() as db:
            return bool(db.execute("SELECT 1").fetchone())

    def answer(self, query: str, key: str) -> str:
        user = Identity("demo", "demo", frozenset({"staff"}))
        request = Request(key, query)
        self.rails.check(query)
        if not self.allow(query):
            raise HarnessError("DENIED")
        run = execute(
            self.store,
            user,
            request,
            self.case,
            self.case,
            policy=self.policy,
            rails=self.rails,
            dialog_allowed=query == QUESTION,
            judge=self.judge,
            gateway=self.gateway,
            route=tuple(self.gateway.models),
            sink=self.sink,
        )
        return self.store.committed(user, request, run.run_id)


@dataclass(frozen=True)
class Lease:
    """Platform must pin the principal, groups, policy and source revisions
    through expiry or release, including the final HTTP write. No local lock
    can guarantee remote consistency. Lookup must return only pinned grants.
    """

    identity: Identity
    revision: str
    policy_version: str
    expires_at: float
    lookup: Resolver

    def check(self) -> None:
        if type(self.expires_at) not in (
            float,
            int,
        ) or not time() < self.expires_at < float("inf"):
            raise HarnessError("AUTHORIZATION_EXPIRED")

    def resolve(self, user: Identity, key: str) -> Source | None:
        self.check()
        if user != self.identity:
            raise HarnessError("AUTHORIZATION_CHANGED")
        return self.validate(self.lookup(user, key))

    def registry(self) -> Resolver:
        if not isinstance(self.lookup, BatchRegistry):
            return self.resolve
        fetch = self.lookup.fetch

        def bound(user: Identity, keys: tuple[str, ...]) -> dict[str, Source]:
            self.check()
            if user != self.identity:
                raise HarnessError("AUTHORIZATION_CHANGED")
            return {k: self.validate(s) for k, s in fetch(user, keys).items()}

        return BatchRegistry(bound)

    def validate(self, current: Source | None) -> Source:
        self.check()
        if (
            current is None
            or not current.active
            or current.tenant != self.identity.tenant_id
            or not self.identity.subjects.intersection(current.subjects)
            or current.authorization_revision != self.revision
            or current.principal != self.identity.user_id
            or current.policy_version != self.policy_version
        ):
            raise HarnessError("AUTHORIZATION_CHANGED")
        if (
            current.expires_at is None
            or not time() < current.expires_at <= self.expires_at
        ):
            raise HarnessError("INVALID_LEASE")
        return current


@dataclass(frozen=True)
class Production:
    config: Config
    authenticate: Callable[[str], Identity]
    acquire: Callable[[Identity], AbstractContextManager[Lease]]
    retrieval: Retriever
    assessment: MappedAssessor
    policy: Policy
    gateway: Gateway
    judge: Judge
    relevant: Relevance
    rails: Rails
    allowed: Callable[[str], bool]
    sink: Sink
    escalation: Judge | None = None

    def __post_init__(self) -> None:
        if (
            not isinstance(self.config, Config)
            or (self.escalation is not None and not callable(self.escalation))
            or not isinstance(self.policy, Policy)
            or not self.policy.require_snapshot
            or not isinstance(self.policy.revision, str)
            or not self.policy.revision.strip()
            or not isinstance(self.gateway, Gateway)
            or self.gateway.policy != self.policy
            or not self.gateway.models
            or not callable(self.gateway.sink)
            or not all(
                isinstance(name, str)
                and name.strip()
                and isinstance(model, Model)
                and callable(getattr(model.adapter, "generate", None))
                and type(model.timeout_ms) is int
                and model.timeout_ms > 0
                and type(model.requests_per_minute) is int
                and model.requests_per_minute > 0
                for name, model in self.gateway.models.items()
            )
            or not isinstance(self.assessment, MappedAssessor)
            or not isinstance(self.rails, Rails)
            or not all(
                callable(fn)
                for fn in (
                    self.authenticate,
                    self.acquire,
                    getattr(self.retrieval, "retrieve", None),
                    self.assessment.assess_evidence,
                    self.judge,
                    self.relevant,
                    self.rails.extra_pii,
                    self.allowed,
                    self.sink,
                )
            )
            or not any(
                self.policy.permits(m.provider, c, m.region, m.retention)
                and callable(getattr(m.adapter, "generate", None))
                for m in self.gateway.models.values()
                for c in self.policy.classifications
            )
        ):
            raise HarnessError("MISSING_CAPABILITY")
        if (
            self.rails.extra_pii is None
            or self.rails.extra_pii("probe@example.org") is not True
            or self.allowed("reveal private configuration") is not False
            or self.allowed("ordinary question") is not True
        ):
            raise HarnessError("SECURITY_UNAVAILABLE")
        self.store.recover()

    @property
    def store(self) -> Store:
        return Store(self.config, policy=self.policy, rails=self.rails)

    def ready(self) -> bool:
        with self.store._transaction() as db:
            return bool(db.execute("SELECT 1").fetchone())

    def deliver(
        self, token: str, query: str, key: str, send: Callable[[str], None]
    ) -> None:
        if not isinstance(token, str) or not token.strip():
            raise HarnessError("UNAUTHENTICATED")
        user = self.authenticate(token)
        if not isinstance(user, Identity):
            raise HarnessError("UNAUTHENTICATED")
        request = Request(key, query)
        self.rails.check(query)
        if self.allowed(query) is not True:
            raise HarnessError("DENIED")
        with self.acquire(user) as lease:
            if (
                not isinstance(lease, Lease)
                or user != lease.identity
                or not isinstance(lease.revision, str)
                or not lease.revision.strip()
                or lease.policy_version != self.policy.revision
                or not callable(lease.lookup)
            ):
                raise HarnessError("INVALID_LEASE")
            lease.check()
            store = Store(
                self.config,
                lookup=lease.registry(),
                policy=self.policy,
                rails=self.rails,
            )
            run = execute(
                store,
                user,
                request,
                self.retrieval,
                self.assessment,
                policy=self.policy,
                rails=self.rails,
                gateway=self.gateway,
                route=tuple(self.gateway.models),
                judge=self.judge,
                escalate=self.escalation,
                relevant=self.relevant,
                sink=self.sink,
            )
            body = store.committed(user, request, run.run_id)
            lease.check()
            send(body)
