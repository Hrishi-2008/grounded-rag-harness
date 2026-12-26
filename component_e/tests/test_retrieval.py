from dataclasses import replace
from importlib import import_module
from importlib.util import find_spec
from threading import Event
from unittest import TestCase, skipUnless
from unittest.mock import patch

from component_e.budget import Ledger
from component_e.contracts import Context, HarnessError, Identity, Request, Run
from component_e.controls import Controls
from component_e.retrieval import ComponentC


@skipUnless(find_spec("c_retrieval"), "Requires team's Component C package")
class RetrievalContractTests(TestCase):
    def test_real_pipeline_with_mock_kb(self) -> None:
        api = import_module("c_retrieval")
        models = import_module("c_retrieval.models")
        chunks = [
            models.Chunk(
                chunk_id=tenant,
                document_id="leave",
                document_version="v1",
                text="annual leave policy",
                page_number=1,
                parent_id=None,
                section_path=(),
                tenant_id=tenant,
                access_control=frozenset({"staff"}),
            )
            for tenant in ("org", "other")
        ]
        adapter = ComponentC(api.MockKB(chunks))
        ctx = Context(
            Identity("u", "org", frozenset({"staff"})),
            Request("key", "annual leave policy"),
            Run("r", "t", 2000),
            Controls(Ledger(2000, lambda: 10), Event()),
        )
        hits = adapter.retrieve(ctx)
        self.assertEqual(hits.references, ("org",))
        self.assertIsInstance(hits.upstream, api.RetrievalResultSet)
        refined = adapter.retrieve(
            replace(ctx, attempt=2, seen=hits.references, missing=("dates",))
        )
        self.assertNotIn("org", refined.references)
        self.assertIn(refined.status, ("empty", "exhausted"))

    def test_redacted_error_contract(self) -> None:
        api = import_module("c_retrieval")
        models = import_module("c_retrieval.models")
        adapter = ComponentC(object())
        ctx = Context(
            Identity("u", "org", frozenset({"staff"})),
            Request("k", "question"),
            Run("r", "t", 2000),
            Controls(Ledger(2000, lambda: 10), Event()),
        )
        result = models.RetrievalResultSet(
            "r",
            "question",
            "keyword",
            "error",
            error=models.ErrorInfo("backend_timeout", "secret text", True),
        )
        with patch.object(api, "retrieve", return_value=result) as retrieve:
            hits = adapter.retrieve(ctx)
            self.assertEqual(hits.error_code, "backend_timeout")
            self.assertTrue(hits.retryable)
            self.assertIsNone(hits.upstream)
            self.assertNotIn("secret text", repr(hits))
            retrieve.return_value = replace(
                result, error=models.ErrorInfo("secret code", "secret text", True)
            )
            self.assertEqual(adapter.retrieve(ctx).error_code, "unknown")
            for invalid in (
                replace(result, error=None),
                replace(result, status="empty"),
            ):
                retrieve.return_value = invalid
                with self.assertRaisesRegex(HarnessError, "INVALID_RETRIEVAL"):
                    adapter.retrieve(ctx)
