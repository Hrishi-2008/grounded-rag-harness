"""Opt-in paired synthetic comparison. Only aggregate results leave this module."""

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter, time

from .budget import Ledger, Purpose, Usage
from .contracts import Config, HarnessError, Identity, Request, Run, Stage
from .controller import execute
from .controls import Controls, Policy
from .entailment import Entailment
from .gateway import Gateway, Generation, InferenceRequest, Model
from .grounding import Premise, Requirement, parse, prompt
from .live import provider
from .runtime import QUESTION
from .scenarios import Scenario
from .store import Store


def compare(root: Path) -> None:
    case = Scenario("live")
    user = Identity("demo", "demo", frozenset({"staff"}))
    source = case.lookup(user, "policy")
    if source is None:
        raise ValueError("Missing fixture")
    item = Premise(
        Requirement("leave", "supported", (source.citation(),), True),
        (case.text,),
        "public",
    )
    policy = Policy(providers=frozenset({"google"}))
    gateway = Gateway({"lite": provider(Path(".env"))}, policy)

    def clock() -> int:
        return int(time() * 1000)

    run = Run("comparison", "synthetic", clock() + 60000, Stage.GENERATING)
    controls = Controls(Ledger(run.deadline_ms, clock), Event())

    def call(name: str, data: str) -> Generation:
        req = InferenceRequest(
            data,
            "public",
            Purpose.GENERATE,
            Usage(len(data.encode()) + 128, 256, 1, 10000, 1),
        )
        start = perf_counter()
        result = asyncio.run(gateway.generate(run, controls, name, req, ("lite",)))
        print(name, round(1000 * (perf_counter() - start), 2), result.usage)
        return result

    data = prompt(item, QUESTION)
    raw = call("basic", data)
    candidate = parse(raw.text)
    print(
        "exact",
        candidate.text == case.text,
        "citation",
        candidate.chunks == ("policy",),
    )
    try:
        decision = parse(
            call(
                "judge",
                "Return JSON with key verdict, chunks [], text yes or no. Does the candidate fully answer the question using only the source and correct citation? "
                + json.dumps([QUESTION, case.text, "policy", raw.text]),
            ).text
        )
        print(
            "same-model decision",
            decision.text if decision.text in {"yes", "no"} else "invalid",
        )

    except (HarnessError, ValueError, TimeoutError):
        print("judge unavailable")

    class Replay:
        async def generate(
            self, request: InferenceRequest, timeout_ms: int
        ) -> Generation:
            if request.prompt != data:
                raise ValueError("Prompt mismatch")
            return raw

    judge = Entailment(root)
    with TemporaryDirectory() as tmp:
        store = Store(Config(Path(tmp) / "runs"), lookup=case.lookup)
        request = Request("paired", QUESTION)
        start = perf_counter()
        completed = execute(
            store,
            user,
            request,
            case,
            case,
            policy=policy,
            gateway=Gateway({"lite": Model("google", Replay(), 5000)}, policy),
            route=("lite",),
            judge=judge,
        )
        body = json.loads(store.committed(user, request, completed.run_id))
        print(
            "replay ms",
            round(1000 * (perf_counter() - start), 2),
            body["status"],
            "exact",
            [s["text"] for s in body["answer_segments"]] == [case.text],
            "citation",
            body["citations"] == ["policy"],
        )


if __name__ == "__main__":
    import sys

    compare(Path(sys.argv[1]))
