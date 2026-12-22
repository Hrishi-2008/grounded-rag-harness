from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import Mock

from component_e.budget import Ledger, Purpose, Usage
from component_e.contracts import (
    Config,
    Context,
    HarnessError,
    Identity,
    Outcome,
    Request,
    Stage,
)
from component_e.controller import (
    Assessment,
    Retrieval,
    execute,
)
from component_e.controls import Controls, Policy, Tool, call_tool
from component_e.dispatch import bounded
from component_e.store import Store
from component_e.synthetic import QUESTION, MockC, MockD, lookup


class ControlTests(TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Config(Path(tmp.name) / "run"), lambda: 1, lookup=lookup)
        self.identity = Identity("u", "t", frozenset({"staff"}))
        self.request = Request("key", QUESTION)

    def test_capacity(self) -> None:
        ledger = Ledger(100, lambda: 1)

        def reserve(i: int) -> bool:
            try:
                return ledger.reserve(str(i), Purpose.GENERATE, Usage(calls=1))
            except HarnessError as exc:
                self.assertEqual(exc.code, "BUDGET_EXHAUSTED")
                return False

        with ThreadPoolExecutor(8) as pool:
            self.assertEqual(sum(pool.map(reserve, range(20))), 7)
        ledger.reserve("check", Purpose.VERIFY, Usage(calls=1))
        for _ in range(2):
            ledger.commit("check", Usage(calls=1))
        self.assertEqual(ledger.used().calls, 8)

    def test_cancel(self) -> None:
        cancel = Event()
        c = Mock(spec=MockC)

        def stop(ctx: Context) -> Retrieval:
            cancel.set()
            return MockC().retrieve(ctx)

        c.retrieve.side_effect = stop
        run = execute(
            self.store, self.identity, self.request, c, MockD(), cancellation=cancel
        )
        self.assertEqual(run.outcome, Outcome.CANCELLED)

    def test_no_progress(self) -> None:
        d = Mock(spec=MockD)
        d.assess.return_value = Assessment("insufficient", missing=("color",))
        run = execute(self.store, self.identity, self.request, MockC(), d)
        self.assertEqual(run.outcome, Outcome.ABSTAINED)
        self.assertEqual(d.assess.call_count, 1)
        self.assertEqual(
            sum(s.stage == Stage.RETRIEVING for s in self.store.history(run.run_id)), 2
        )

    def test_recheck(self) -> None:
        d = Mock(spec=MockD)

        def assess(ctx: Context, hits: Retrieval) -> Assessment:
            package = MockD().assess(ctx, hits).package
            assert package
            return Assessment(
                "sufficient",
                package=replace(
                    package,
                    requirements=(replace(package.requirements[0], synthesize=True),),
                ),
            )

        d.assess.side_effect = assess
        run = execute(self.store, self.identity, self.request, MockC(), d)
        self.assertEqual(run.outcome, Outcome.VERIFIED)
        self.assertEqual(
            sum(s.stage == Stage.VERIFYING for s in self.store.history(run.run_id)), 2
        )

    def test_isolation(self) -> None:
        invoke = Mock()
        tool = Tool(
            "other", self.identity.subjects, "public", Purpose.RETRIEVE, bool, invoke
        )
        with self.assertRaisesRegex(HarnessError, "DENIED"):
            call_tool(
                {("kb", "read"): tool},
                "kb",
                "read",
                {"id": "x"},
                self.identity,
                Policy(),
                Controls(Ledger(100, lambda: 1), Event()),
                "tool",
            )
        invoke.assert_not_called()

    def test_expiry_after_retrieval(self) -> None:
        c = Mock(spec=MockC)

        def late(ctx: Context) -> Retrieval:
            self.store.clock = lambda: ctx.run.deadline_ms
            return MockC().retrieve(ctx)

        c.retrieve.side_effect = late
        d = Mock(spec=MockD)
        run = execute(self.store, self.identity, self.request, c, d)
        self.assertEqual(run.outcome, Outcome.FAILED)
        d.assess.assert_not_called()

    def test_hung_adapter(self) -> None:
        stop = Event()
        try:
            with self.assertRaisesRegex(HarnessError, "TIMEOUT"):
                bounded(stop.wait, Controls(Ledger(500, lambda: 1), Event()), 10)
        finally:
            stop.set()

    def test_quota_does_not_block_retries(self) -> None:
        store = Store(replace(self.store.config, tenant_limit=1))
        store.admit(self.identity, self.request)
        self.assertFalse(store.admit(self.identity, self.request)[1])
        with self.assertRaisesRegex(HarnessError, "TENANT_QUOTA"):
            store.admit(self.identity, Request("other", QUESTION))

    def test_overrun_is_charged(self) -> None:
        ledger = Ledger(100, lambda: 1)
        ledger.reserve("one", Purpose.GENERATE, Usage(inputs=10))
        with self.assertRaisesRegex(HarnessError, "OVER_ESTIMATE"):
            ledger.commit("one", Usage(inputs=20))
        self.assertEqual(ledger.used().inputs, 20)
