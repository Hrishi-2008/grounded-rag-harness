"""Authenticated platforms can inject their own C/D adapters into execute."""

from pathlib import Path

from .contracts import Config, HarnessError, Identity, Request
from .controller import execute
from .controls import Policy
from .entailment import Entailment
from .gateway import Gateway
from .integrations import dialog, privacy, telemetry
from .live import provider
from .scenarios import Scenario
from .store import Store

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
