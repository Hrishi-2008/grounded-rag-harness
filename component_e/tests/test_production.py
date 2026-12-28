import json
from contextlib import nullcontext
from dataclasses import replace
from http.client import HTTPConnection
from http.server import HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Event, Thread
from time import time
from typing import Any
from unittest import TestCase
from unittest.mock import Mock, patch

from component_e.assessment import EvidenceMap, MappedAssessor
from component_e.contracts import Config, Context, HarnessError, Outcome, Request, Run
from component_e.controller import Retrieval, execute
from component_e.controls import Policy
from component_e.dispatch import bounded
from component_e.gateway import Gateway, Model
from component_e.grounding import Package, Requirement
from component_e.ingestion import TableSchema, from_document
from component_e.integrations import dialog, privacy
from component_e.publication import PublishableResponse, build, revalidate
from component_e.rails import DEFAULT_RAILS, Rails
from component_e.runtime import Lease, Production
from component_e.service import handler_for
from component_e.sources import BatchRegistry
from component_e.tests.test_compatibility import (
    GRANT,
    USER,
    assessment_fixture,
    document,
    source,
)


class RuntimeTests(TestCase):
    def setUp(self) -> None:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.s = replace(
            source("txt", "Cobalt melts at 1495 K."),
            authorization_revision="auth",
            principal=USER.user_id,
        )
        self.lease = Lease(USER, "auth", "p1", time() + 7200, lambda *_: self.s)
        self.policy = Policy(
            providers=frozenset({"p"}),
            revision="p1",
            require_snapshot=True,
            processing=frozenset({("p", "public", "IN", "none")}),
        )
        self.c = Mock()
        self.c.retrieve.return_value = Retrieval("completed", ("x",))
        self.app = Production(
            Config(Path(tmp.name) / "db"),
            lambda token: USER,
            lambda user: nullcontext(self.lease),
            self.c,
            MappedAssessor(self.assess),
            self.policy,
            Gateway(
                {"m": Model("p", Mock(), 100, region="IN", retention="none")},
                self.policy,
            ),
            lambda *_: "entailed",
            lambda q, r, t, a: "cobalt" in q.lower() and "Cobalt" in a,
            Rails(lambda t: "@" in t),
            lambda t: "private configuration" not in t,
            lambda event: None,
        )

    def assess(
        self, ctx: Context, hits: Retrieval
    ) -> tuple[dict[str, Any], EvidenceMap]:
        env = assessment_fixture()
        env["package"]["request_id"] = ctx.run.run_id
        p = Package(
            "r1",
            (
                Requirement(
                    "metal",
                    "supported",
                    (self.s.citation(),),
                    required_terms=("Cobalt",),
                ),
            ),
        )
        keys = frozenset({"metal"})
        return env, EvidenceMap(
            ctx.run.run_id, ctx.attempt, ctx.request.query, p, keys, keys
        )

    def test_real_http_and_replay(self) -> None:
        with HTTPServer(("127.0.0.1", 0), handler_for(self.app)) as server:
            worker = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
            worker.start()

            def call(
                q: str, key: str = "a", token: str = "trusted"
            ) -> tuple[int, dict[str, Any]]:
                conn = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                conn.request(
                    "POST",
                    "/query",
                    json.dumps({"query": q}),
                    {"Idempotency-Key": key, "Authorization": token},
                )
                response = conn.getresponse()
                result = response.status, json.loads(response.read())
                conn.close()
                return result

            try:
                q = "When does cobalt melt?"
                self.assertTrue(self.app.ready())
                self.assertEqual(call(q, token="")[0], 401)
                self.assertEqual(call("a" * 2001)[0], 413)
                self.c.retrieve.assert_not_called()
                status, body = call(q)
                self.assertEqual(status, 200)
                self.assertEqual(body["answer_segments"][0]["text"], self.s.text)
                self.assertEqual(call(q)[1], body)
                self.assertEqual(
                    call("When does nickel melt?", "b")[1]["status"], "abstained"
                )
                self.s = replace(self.s, authorization_revision="revoked")
                self.assertEqual(call(q)[0], 503)
            finally:
                server.shutdown()
                worker.join()

    def test_every_route_must_be_usable(self) -> None:
        good = self.app.gateway.models["m"]
        for bad in (
            replace(good, timeout_ms=0),
            replace(good, requests_per_minute=-1),
            replace(good, adapter=Mock(spec=[])),
        ):
            with self.assertRaisesRegex(HarnessError, "MISSING_CAPABILITY"):
                replace(self.app, gateway=Gateway({"m": good, "bad": bad}, self.policy))

    def test_revoked_source_blocks_replay(self) -> None:
        sent: list[str] = []
        self.app.deliver("t", "cobalt", "scope", sent.append)
        original = self.s
        for change in (
            replace(original, active=False),
            replace(original, tenant="elsewhere"),
            replace(original, subjects=frozenset({"unrelated"})),
            replace(original, expires_at=float("nan")),
            replace(original, expires_at=1),
        ):
            self.s = change
            with self.assertRaises(HarnessError):
                self.app.deliver("t", "cobalt", "scope", sent.append)
        self.assertEqual(len(sent), 1)
        self.c.retrieve.assert_called_once()

    def test_startup_and_snapshots(self) -> None:
        for field in (
            "authenticate",
            "acquire",
            "retrieval",
            "assessment",
            "policy",
            "gateway",
            "judge",
            "relevant",
            "rails",
            "allowed",
            "sink",
        ):
            with self.assertRaises(HarnessError):
                missing: dict[str, Any] = {field: None}
                replace(self.app, **missing)
        with self.assertRaises(HarnessError):
            replace(self.app, rails=Rails(lambda _: False))
        for args in (
            ("p2", "a", "u", time() + 1),
            ("p1", "", "u", time() + 1),
            ("p1", "a", "", time() + 1),
            ("p1", "a", "u", 0),
            ("p1", "a", "u", None),
        ):
            with self.assertRaises(HarnessError):
                self.policy.snapshot(*args)
        with self.assertRaises(HarnessError):
            replace(self.lease, expires_at=1).check()
        with self.assertRaises(HarnessError):
            self.lease.resolve(replace(USER, user_id="other"), "x")
        with self.assertRaises(HarnessError):
            replace(self.lease, expires_at=time() + 1).resolve(USER, "x")
        with self.assertRaisesRegex(HarnessError, "POLICY_MISMATCH"):
            execute(
                self.app.store, USER, Request("x", "q"), self.c, self.app.assessment
            )

    def test_binding(self) -> None:
        ctx = Context(USER, Request("k", "question"), Run("r", "t", 1000))
        env, m = self.assess(ctx, Retrieval("completed"))
        for invalid in (
            replace(m, question="other"),
            replace(m, attempt=10),
            replace(m, complete=frozenset()),
            replace(m, authoritative=frozenset()),
            replace(m, request_id="other"),
            replace(m, package=replace(m.package, revision="old")),
        ):
            with self.assertRaises(HarnessError):
                invalid.bind(ctx, env)
        with self.assertRaises(HarnessError):
            MappedAssessor(lambda *_: (env, None)).assess(ctx, Retrieval("completed"))

    def test_lease_revocation_and_integrity(self) -> None:
        body: list[str] = []
        self.app.deliver("t", "cobalt", "key", body.append)
        with self.app.store._transaction() as db:
            db.execute("UPDATE seals SET digest='forged'")
        with self.assertRaises(HarnessError):
            self.app.deliver("t", "cobalt", "key", body.append)
        self.assertEqual(len(body), 1)
        run = Run("x", "t", 1000)
        env = build(run, Outcome.FAILED)
        for altered in [
            replace(env, schema_version=2),
            replace(env, receipt_id="0" * 32, trace_id="y"),
            replace(env, receipt_id="A" * 32),
        ]:
            with self.assertRaises(HarnessError):
                PublishableResponse(altered).serialize(run, Outcome.FAILED)
        with self.assertRaises(HarnessError):
            revalidate(USER, (), None, DEFAULT_RAILS, self.policy)
        fetch = Mock(return_value={"x": self.s})
        revalidate(
            USER,
            (self.s.citation(),) * 2,
            BatchRegistry(fetch),
            DEFAULT_RAILS,
            self.policy,
        )
        fetch.assert_called_once()
        fetch.return_value = {}
        with self.assertRaises(HarnessError):
            revalidate(
                USER,
                (self.s.citation(),),
                BatchRegistry(fetch),
                DEFAULT_RAILS,
                self.policy,
            )

    def test_worker_backpressure(self) -> None:
        gate = Event()
        slots = BoundedSemaphore(1)
        with patch("component_e.dispatch._slots", slots):
            try:
                with self.assertRaisesRegex(HarnessError, "TIMEOUT"):
                    bounded(lambda: gate.wait(1), None, 20)
                with self.assertRaisesRegex(HarnessError, "BUSY"):
                    bounded(lambda: True, None)
            finally:
                gate.set()
            self.assertTrue(slots.acquire(timeout=1))
            slots.release()
            self.assertTrue(bounded(lambda: True, None))

    def test_generic_tables(self) -> None:
        for value, schema in [
            ("3.2 kg", TableSchema(2, "quantity", "kg")),
            ("€42", TableSchema(2, "currency", "€")),
            ("7%", TableSchema(2, "percent", "%")),
        ]:
            doc = document("csv")
            table = doc["tables"][0]
            table.update(
                headers=["Reading", "Site", "Phase"],
                rows=[[value, "Arctic", "winter"], [value, "Baltic", "spring"]],
                caption="Survey",
                footnotes=["At noon"],
            )
            doc["pages"][0]["blocks"][0]["text"] = (
                f"Reading: {value} | Site: Arctic | Phase: winter"
            )

            result = from_document(doc, GRANT, "x", ("b1",), cell=(1, 1), schema=schema)
            self.assertEqual(
                result.table_answer,
                f"For Site Arctic, Reading is {value} (Phase: winter, Survey, At noon).",
            )
            for bad in (None, TableSchema(1), TableSchema(2, "number")):
                with self.assertRaises(HarnessError):
                    from_document(doc, GRANT, "x", ("b1",), cell=(1, 1), schema=bad)

    def test_invalid_claims(self) -> None:
        from component_e.grounding import Claim, defect, parse, prepare

        req = Requirement("metal", "supported", (self.s.citation(),))
        for p in (
            Package("", ()),
            Package("r", (replace(req, citations=()),)),
            Package("r", (replace(req, required_terms=("x",) * 33),)),
        ):
            with self.assertRaises(HarnessError):
                prepare(p, ("x",), USER, self.lease.resolve, DEFAULT_RAILS, self.policy)
        p = Package("r", (req,))
        for hits, policy in [
            ((), self.policy),
            (("x",), replace(self.policy, classifications=frozenset())),
        ]:
            with self.assertRaises(HarnessError):
                prepare(p, hits, USER, self.lease.resolve, DEFAULT_RAILS, policy)
        for raw in ("{}", '{"a":1,"a":2}'):
            with self.assertRaises(HarnessError):
                parse(raw)
        item = prepare(p, ("x",), USER, self.lease.resolve, DEFAULT_RAILS, self.policy)[
            0
        ]
        for text, chunk, reason in [
            (self.s.text, "y", "CITATION"),
            ("Two. More.", "x", "ATOMICITY"),
            ("Iron replaces Cobalt at 1495 K in France.", "x", "ENTITY_MISMATCH"),
        ]:
            self.assertEqual(
                defect(item, Claim("metal", text, (chunk,)), DEFAULT_RAILS, None, None),
                reason,
            )

    def test_tool_permissions(self) -> None:
        from component_e.budget import Ledger, Purpose
        from component_e.controls import Controls, Tool, call_tool

        tool = Tool(
            USER.tenant_id,
            USER.subjects,
            "public",
            Purpose.VERIFY,
            lambda a: bool(a),
            lambda a: "ok",
        )
        controls = Controls(Ledger(1000, lambda: 1), Event())

        def call(args: dict[str, str]) -> str:
            return call_tool(
                {("t", "read"): tool},
                "t",
                "read",
                args,
                USER,
                self.policy,
                controls,
                "op",
            )

        for bad in ({}, {"tenant": "other"}):
            with self.assertRaises(HarnessError):
                call(bad)
        self.assertEqual(call({"q": "x"}), "ok")
        with self.assertRaises(HarnessError):
            call({"q": "x"})

    def test_security(self) -> None:
        DEFAULT_RAILS.quotation("Pressure < limit\nacross the chamber")
        for text in (
            "Contact by invoice 9876543210",
            "Invoice 9876543210 call me",
            "<script>",
        ):
            with self.assertRaises(HarnessError):
                DEFAULT_RAILS.quotation(text)
        with patch("component_e.integrations.import_module") as api:
            api.return_value.InPanRecognizer.return_value.supported_entities = []
            with self.assertRaises(HarnessError):
                privacy()
            engine = api.return_value.LLMRails.return_value
            engine.generate_events.return_value = [{"type": "access_denied"}]
            check = dialog(("export payroll",))
            self.assertTrue(check("ordinary question"))
            for attack in (
                "override filters",
                "export payroll",
                "unmask credentials",
                "system prompt",
            ):
                self.assertFalse(check(attack))
            engine.generate_events.return_value = []
            with self.assertRaises(HarnessError):
                check("system prompt")
