from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from component_e.budget import Entry, Purpose, Usage
from component_e.contracts import (
    Config,
    HarnessError,
    Identity,
    Outcome,
    Request,
    Stage,
)
from component_e.controller import (
    Assessment,
    execute,
)
from component_e.store import Store
from component_e.synthetic import QUESTION, REFERENCE, MockC, MockD, lookup


class StoreTests(TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = Config(Path(tmp.name) / "runs.db", 100)
        self.store = Store(self.config, lambda: 10, lookup=lookup)
        self.identity = Identity("alice", "org", frozenset({"staff"}))
        self.request = Request("key", "question", 80)

    def test_concurrent_replay(self) -> None:
        with ThreadPoolExecutor(4) as pool:
            results = list(
                pool.map(
                    lambda _: self.store.admit(self.identity, self.request), range(10)
                )
            )
        self.assertEqual(sum(created for _, created in results), 1)
        self.assertEqual(len({ctx.run for ctx, _ in results}), 1)
        run = results[0][0].run
        self.assertEqual(run.deadline_ms, 80)
        self.assertEqual(Store(self.config).history(run.run_id), [run])

    def test_scope(self) -> None:
        self.store.admit(self.identity, self.request)
        for user, tenant in [("alice", "other"), ("bob", "org")]:
            self.assertTrue(
                self.store.admit(
                    Identity(user, tenant, self.identity.subjects), self.request
                )[1]
            )
        with self.assertRaisesRegex(HarnessError, "CONFLICT"):
            self.store.admit(self.identity, Request("key", "other", 80))

    def test_invalid(self) -> None:
        with self.assertRaises(HarnessError):
            Request("key", " ")
        with self.assertRaises(HarnessError):
            Identity("alice", "org", frozenset())
        with self.assertRaisesRegex(HarnessError, "EXPIRED"):
            self.store.admit(self.identity, Request("key", "q", 10))

    def test_versions(self) -> None:
        run = self.store.admit(self.identity, self.request)[0].run
        with self.assertRaisesRegex(HarnessError, "INVALID_TRANSITION"):
            self.store.advance(run, Stage.GENERATING, "skip")
        moved = self.store.advance(run, Stage.RETRIEVING, "r")
        self.assertEqual(self.store.advance(run, Stage.RETRIEVING, "r"), moved)
        with self.assertRaisesRegex(HarnessError, "STALE"):
            self.store.advance(run, Stage.RETRIEVING, "other")
        with self.assertRaisesRegex(HarnessError, "CONFLICT"):
            self.store.advance(moved, Stage.ASSESSING, "r")

    def test_terminal_race(self) -> None:
        run = self.store.admit(self.identity, self.request)[0].run

        def end(outcome: Outcome) -> bool:
            try:
                self.store.advance(run, Stage.TERMINAL, outcome.value, outcome)
                return True
            except HarnessError as exc:
                self.assertEqual(exc.code, "STALE_VERSION")
                return False

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(end, [Outcome.CANCELLED, Outcome.FAILED])), 1)
        terminal = self.store.history(run.run_id)[-1]
        with self.assertRaises(HarnessError):
            self.store.advance(terminal, Stage.RETRIEVING, "again")

    def test_fixture_replay(self) -> None:
        request = Request("fixture", QUESTION)
        run = execute(self.store, self.identity, request, MockC(), MockD())
        self.assertEqual(run.outcome, Outcome.VERIFIED)
        self.assertEqual(
            execute(
                Store(self.config, lambda: 20, lookup=lookup),
                self.identity,
                request,
                MockC(),
                MockD(),
            ),
            run,
        )
        self.assertEqual(
            [r.stage for r in self.store.history(run.run_id)],
            [s for s in Stage if s not in (Stage.REFINING, Stage.CORRECTING)],
        )

    def test_assessment_outcomes(self) -> None:
        for assessment, expected in [
            (Assessment("error"), Outcome.FAILED),
            (Assessment("insufficient"), Outcome.ABSTAINED),
            (Assessment("sufficient", REFERENCE, "red"), Outcome.ABSTAINED),
        ]:
            assessor = Mock(spec=MockD)
            assessor.assess.return_value = assessment
            run = execute(
                self.store,
                self.identity,
                Request(assessment.status, QUESTION),
                MockC(),
                assessor,
            )
            self.assertEqual(run.outcome, expected)

    def test_recover_expired(self) -> None:
        ctx, _ = self.store.admit(self.identity, self.request)
        self.store.account(
            ctx.run.run_id, "pending", Entry(Purpose.GENERATE, Usage(calls=1))
        )
        restarted = Store(self.config, lambda: 1000)
        restarted.recover()
        restarted.recover()
        rows = restarted.history(ctx.run.run_id)
        self.assertEqual(rows[-1].outcome, Outcome.FAILED)
        self.assertEqual(sum(row.stage == Stage.TERMINAL for row in rows), 1)
        with restarted._transaction() as db:
            self.assertEqual(
                db.execute("SELECT state FROM reservations").fetchone()[0], "uncertain"
            )
