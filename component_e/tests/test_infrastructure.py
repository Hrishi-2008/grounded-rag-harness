import asyncio
import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock

from component_e.budget import Ledger, Purpose, Usage
from component_e.contracts import Config, HarnessError, Identity, Request, Run, Stage
from component_e.controller import execute
from component_e.controls import Controls, Policy
from component_e.gateway import (
    Gateway,
    Generation,
    InferenceRequest,
    Model,
    ProviderError,
    RateLimited,
)
from component_e.gemini import Gemini
from component_e.routing import choose
from component_e.store import Store
from component_e.synthetic import QUESTION, REFERENCE, MockC, MockD, lookup
from component_e.telemetry import Observation


class PublicationTests(TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.db"
        self.store = Store(Config(self.path), lookup=lookup)
        self.user = Identity("alice", "org", frozenset({"staff"}))
        self.request = Request("private-key", QUESTION)

    def test_replay_and_scope(self) -> None:
        events: list[Observation] = []
        run = execute(
            self.store, self.user, self.request, MockC(), MockD(), sink=events.append
        )
        body = self.store.committed(self.user, self.request, run.run_id)
        envelope = json.loads(body)
        self.assertEqual(envelope["citations"], [REFERENCE])
        self.assertEqual(envelope["answer_segments"][0]["text"], "blue")
        replay = execute(self.store, self.user, self.request, MockC(), MockD())
        self.assertEqual(
            self.store.committed(self.user, self.request, replay.run_id), body
        )
        with self.assertRaisesRegex(HarnessError, "UNAVAILABLE"):
            self.store.committed(
                Identity("alice", "other", self.user.subjects), self.request, run.run_id
            )
        self.assertEqual(events[-2].run.stage, Stage.TERMINAL)
        self.assertEqual(events[-1].run.stage, Stage.FINALIZING)
        for private in (QUESTION, "alice", "private-key"):
            self.assertNotIn(private, repr(events))

    def test_terminal_write_rollback(self) -> None:
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("""CREATE TRIGGER fail_terminal BEFORE INSERT ON events
                WHEN NEW.stage='TERMINAL' BEGIN SELECT RAISE(ABORT, 'disk failure'); END""")
        with self.assertRaisesRegex(HarnessError, "PERSISTENCE_FAILED"):
            execute(self.store, self.user, self.request, MockC(), MockD())
        ctx, _ = self.store.admit(self.user, self.request)
        self.assertEqual(ctx.run.stage, Stage.COMMITTING)
        with self.assertRaisesRegex(HarnessError, "UNAVAILABLE"):
            self.store.committed(self.user, self.request, ctx.run.run_id)


class GatewayTests(IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.controls = Controls(Ledger(1000, lambda: 1), Event())
        self.snapshot = Run("r", "t", 1000, Stage.GENERATING)
        self.request = InferenceRequest(
            "private prompt", "public", Purpose.GENERATE, Usage(20, 15, 1, 100, 1)
        )
        self.first = AsyncMock()
        self.second = AsyncMock()
        self.events: list[Observation] = []
        self.gateway = Gateway(
            {
                "first": Model("allowed", self.first, 20),
                "second": Model("allowed", self.second, 500),
            },
            Policy(providers=frozenset({"allowed"})),
            sink=self.events.append,
        )

    async def test_backpressure_and_missing_grant(self) -> None:
        gateway = Gateway(self.gateway.models, self.gateway.policy, concurrency=1)
        gateway.slots.acquire()
        try:
            with self.assertRaisesRegex(ProviderError, "LOCAL_BUSY"):
                await gateway.generate(
                    self.snapshot, self.controls, "busy", self.request, ("first",)
                )
        finally:
            gateway.slots.release()
        with self.assertRaisesRegex(ProviderError, "MISSING_AUTHORIZATION"):
            await gateway.generate(
                self.snapshot,
                self.controls,
                "grant",
                replace(self.request, evidence_prompt=True),
                ("first",),
            )
        self.first.generate.assert_not_called()
        self.assertEqual(self.controls.ledger.used(), Usage())

    async def test_timeout_keeps_hold(self) -> None:
        async def slow(request: InferenceRequest, timeout_ms: int) -> Generation:
            await asyncio.sleep(2)
            raise AssertionError

        self.first.generate.side_effect = slow
        with self.assertRaisesRegex(ProviderError, "TIMEOUT"):
            await self.gateway.generate(
                self.snapshot, self.controls, "one", self.request, ("first",)
            )
        self.assertEqual(self.controls.ledger.used(), self.request.estimate)
        self.assertNotIn("private prompt", repr(self.events))

    async def test_rate_limit_fallback(self) -> None:
        self.first.generate.side_effect = RateLimited("BUSY")
        self.second.generate.return_value = Generation(
            "candidate", Usage(10, 5, 1, 20, 1)
        )
        result = await self.gateway.generate(
            self.snapshot, self.controls, "two", self.request, ("first", "second")
        )
        self.assertEqual(result.text, "candidate")
        self.assertEqual(self.controls.ledger.used(), Usage(10, 5, 2, 20, 2))

    async def test_denied_provider(self) -> None:
        gateway = Gateway(self.gateway.models, Policy())
        with self.assertRaisesRegex(HarnessError, "DENIED"):
            await gateway.generate(
                self.snapshot, self.controls, "three", self.request, ("first",)
            )
        self.first.generate.assert_not_called()

    async def test_hosted_accounting(self) -> None:
        client = AsyncMock()
        client.post.return_value = Mock(status_code=200)
        client.post.return_value.json.return_value = {
            "candidates": [
                {"content": {"parts": [{"text": "[]"}]}, "finishReason": "STOP"}
            ],
            "usageMetadata": {
                "promptTokenCount": 6,
                "totalTokenCount": 9,
                "cachedContentTokenCount": 2,
            },
        }
        adapter = Gemini(client, "gemini-example", 1000000, 2000000)
        gateway = Gateway(
            {"host": Model("allowed", adapter, 500, 1)},
            self.gateway.policy,
            sink=self.events.append,
        )
        result = await gateway.generate(
            self.snapshot, self.controls, "first", self.request, ("host",)
        )
        self.assertEqual(result.usage, Usage(6, 3, 1, 12, 1))
        self.assertEqual(self.events[-1].cached_inputs, 2)
        self.assertIsNone(self.events[-1].ttft_ms)
        with self.assertRaisesRegex(ProviderError, "LOCAL_RATE_LIMIT"):
            await gateway.generate(
                self.snapshot, self.controls, "second", self.request, ("host",)
            )
        client.post.assert_awaited_once()

    async def test_permanent_failure_stops_fallback(self) -> None:
        self.first.generate.side_effect = ProviderError("PROVIDER_REJECTED")
        with self.assertRaisesRegex(ProviderError, "PROVIDER_REJECTED"):
            await self.gateway.generate(
                self.snapshot,
                self.controls,
                "denied",
                self.request,
                ("first", "second"),
            )
        self.second.generate.assert_not_called()

    async def test_permanent_failure_during_timeout_race_stops_fallback(self) -> None:
        """Reliably exercise the race where timeout cancels wait() on the same tick task fails."""
        real_wait = asyncio.wait

        async def racing_wait(fs, *args, **kwargs):
            # Ensure the task has deterministically completed with ProviderError
            # before simulating cancellation arriving on the same event-loop tick.
            await asyncio.gather(*fs, return_exceptions=True)
            raise asyncio.CancelledError

        self.first.generate.side_effect = ProviderError("PROVIDER_REJECTED")
        with self.assertRaisesRegex(ProviderError, "PROVIDER_REJECTED"):
            from unittest.mock import patch

            with patch("component_e.gateway.asyncio.wait", side_effect=racing_wait):
                await self.gateway.generate(
                    self.snapshot,
                    self.controls,
                    "race",
                    self.request,
                    ("first", "second"),
                )
        self.second.generate.assert_not_called()

    async def test_rate_limit_during_timeout_race_commits_and_falls_back(self) -> None:
        """If timeout cancels wait() on the same tick RateLimited completes, still fall back cleanly."""
        real_wait = asyncio.wait
        fired = False

        async def racing_wait(fs, *args, **kwargs):
            nonlocal fired
            if not fired:
                fired = True
                # Ensure task has deterministically completed with RateLimited
                # before simulating cancellation arriving on the same tick.
                await asyncio.gather(*fs, return_exceptions=True)
                raise asyncio.CancelledError
            return await real_wait(fs, *args, **kwargs)

        self.first.generate.side_effect = RateLimited("BUSY")
        self.second.generate.return_value = Generation(
            "candidate", Usage(10, 5, 1, 20, 1)
        )
        from unittest.mock import patch

        with patch("component_e.gateway.asyncio.wait", side_effect=racing_wait):
            result = await self.gateway.generate(
                self.snapshot,
                self.controls,
                "rl-race",
                self.request,
                ("first", "second"),
            )
        self.assertEqual(result.text, "candidate")
        self.assertEqual(self.controls.ledger.used(), Usage(10, 5, 2, 20, 2))

    def test_route_priority(self) -> None:
        models = {
            "general": Model("allowed", self.first, 100),
            "expert": Model("allowed", self.second, 100, method="specialized"),
        }

        def route(exact: bool, supported: bool = True) -> str:
            return choose(
                self.controls,
                self.gateway.policy,
                models,
                supported=supported,
                exact_span=exact,
                classification="public",
                task="synthesis",
                verification_ms=100,
            ).method

        self.assertEqual(route(True), "extract")
        self.assertEqual(route(True, False), "abstain")
        self.assertEqual(route(False), "specialized")
        del models["expert"]
        self.assertEqual(route(False), "generate")

    async def test_time_reserve(self) -> None:
        with self.assertRaisesRegex(ProviderError, "DEADLINE_RESERVE"):
            await self.gateway.generate(
                self.snapshot,
                self.controls,
                "late",
                replace(self.request, reserve_ms=1000),
                ("first",),
            )
        self.first.generate.assert_not_called()

    async def test_cancel_active_call(self) -> None:
        stopped = asyncio.Event()

        async def slow(request: InferenceRequest, timeout_ms: int) -> Generation:
            self.controls.cancelled.set()
            try:
                await asyncio.sleep(10)
            finally:
                stopped.set()
            raise AssertionError

        self.second.generate.side_effect = slow
        with self.assertRaisesRegex(HarnessError, "CANCELLED"):
            await self.gateway.generate(
                self.snapshot, self.controls, "active", self.request, ("second",)
            )
        self.assertTrue(stopped.is_set())
        self.assertEqual(self.controls.ledger.used(), self.request.estimate)
