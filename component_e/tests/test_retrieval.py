from dataclasses import replace
from importlib import import_module
from importlib.util import find_spec
from threading import Event
from unittest import TestCase, skipUnless

from component_e.budget import Ledger
from component_e.contracts import Context, Identity, Request, Run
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
