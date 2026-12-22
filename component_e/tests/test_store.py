from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from component_e.contracts import Config, HarnessError, Identity, Request
from component_e.store import Store


class StoreTests(TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = Config(Path(tmp.name) / "runs.db", 100)
        self.store = Store(self.config, lambda: 10)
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
