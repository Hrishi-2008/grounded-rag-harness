"""Opt-in provider smoke test. Sends only synthetic data."""

import asyncio
from importlib import import_module
from pathlib import Path
from threading import Event
from time import time
from uuid import uuid4

from .budget import Ledger, Purpose, Usage
from .contracts import Run, Stage
from .controls import Controls, Policy
from .gateway import Gateway, InferenceRequest, Model
from .gemini import Gemini, Response
from .grounding import parse
from .telemetry import Observation


class Transport:
    def __init__(self, key: str):
        self._key = key

    async def post(
        self, url: str, *, json: dict[str, object], timeout: float
    ) -> Response:
        http = import_module("httpx")
        if not url.startswith(
            "https://generativelanguage.googleapis.com/v1beta/models/"
        ):
            raise ValueError("Invalid endpoint")
        try:
            async with http.AsyncClient(
                trust_env=False, follow_redirects=False
            ) as client:
                response: Response = await client.post(
                    url,
                    json=json,
                    timeout=timeout,
                    headers={"x-goog-api-key": self._key},
                )
                return response
        except http.TransportError:
            raise OSError("Transport unavailable") from None


def provider(path: Path) -> Model:
    key = next(
        (
            line.split("=", 1)[1].strip()
            for line in path.read_text().splitlines()
            if line.startswith("GEMINI_API_KEY=")
        ),
        "",
    )
    if not key:
        raise ValueError("Missing Gemini credential")
    return Model(
        "google",
        Gemini(Transport(key), "gemini-3.1-flash-lite", 250000, 1500000),
        45000,
    )


async def smoke() -> None:
    events: list[Observation] = []
    gateway = Gateway(
        {"lite": provider(Path(".env"))},
        Policy(providers=frozenset({"google"})),
        sink=events.append,
    )

    def clock() -> int:
        return int(time() * 1000)

    run = Run(uuid4().hex, uuid4().hex, clock() + 50000, Stage.GENERATING)
    controls = Controls(Ledger(run.deadline_ms, clock), Event())
    request = InferenceRequest(
        'Return key office, chunks ["o1"], text a paraphrase of: The office is shut on Sundays.',
        "public",
        Purpose.GENERATE,
        Usage(512, 512, 1, 1000, 1),
        1000,
    )
    result = await gateway.generate(run, controls, "smoke", request, ("lite",))
    claim = parse(result.text)
    if claim.key != "office" or claim.chunks != ("o1",):
        raise ValueError("Unexpected schema")
    print(result.usage, round(events[0].elapsed_ms, 2))


if __name__ == "__main__":
    asyncio.run(smoke())
