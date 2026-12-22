"""Buffered generateContent adapter. Supply an authenticated async HTTP client."""

import re
from dataclasses import dataclass
from typing import Protocol

from .budget import Usage
from .gateway import Generation, InferenceRequest, ProviderError, RateLimited


class Response(Protocol):
    @property
    def status_code(self) -> int: ...
    def json(self) -> object: ...


class Client(Protocol):
    async def post(
        self, url: str, *, json: dict[str, object], timeout: float
    ) -> Response: ...


@dataclass(frozen=True)
class Gemini:
    client: Client
    model: str
    input_micros_per_million: int
    output_micros_per_million: int

    def __post_init__(self) -> None:
        if (
            not re.fullmatch(r"gemini-[a-zA-Z0-9.-]+", self.model)
            or min(self.input_micros_per_million, self.output_micros_per_million) < 0
        ):
            raise ValueError("Invalid model configuration")

    def cost(self, inputs: int, outputs: int) -> int:
        return (
            inputs * self.input_micros_per_million
            + outputs * self.output_micros_per_million
            + 999999
        ) // 1000000

    async def generate(self, request: InferenceRequest, timeout_ms: int) -> Generation:
        cap = request.estimate
        if (
            cap.outputs < 1
            or cap.inputs < len(request.prompt.encode())
            or cap.micro_usd < self.cost(cap.inputs, cap.outputs)
        ):
            raise ProviderError("INVALID_ESTIMATE")
        response = await self.client.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
            json={
                "contents": [{"parts": [{"text": request.prompt}]}],
                "generationConfig": {
                    "maxOutputTokens": cap.outputs,
                    "responseMimeType": "application/json",
                    "responseSchema": {
                        "type": "OBJECT",
                        "required": ["key", "text", "chunks"],
                        "properties": {
                            "key": {"type": "STRING"},
                            "text": {"type": "STRING"},
                            "chunks": {"type": "ARRAY", "items": {"type": "STRING"}},
                        },
                    },
                },
            },
            timeout=timeout_ms / 1000,
        )
        if response.status_code == 429:
            raise RateLimited("RATE_LIMITED")
        if response.status_code >= 500:
            raise OSError("PROVIDER_UNAVAILABLE")
        if response.status_code != 200:
            raise ProviderError("PROVIDER_REJECTED")
        try:
            body = response.json()
            if not isinstance(body, dict):
                raise TypeError
            meta = body["usageMetadata"]
            inputs, total = meta["promptTokenCount"], meta["totalTokenCount"]
            candidate = body["candidates"][0]
            parts = candidate["content"]["parts"]
            if (
                type(inputs) is not int
                or type(total) is not int
                or total < inputs
                or candidate["finishReason"] != "STOP"
                or len(parts) != 1
                or not isinstance(parts[0]["text"], str)
            ):
                raise ValueError
            cached = meta.get("cachedContentTokenCount")
            if cached is not None and (
                type(cached) is not int or not 0 <= cached <= inputs
            ):
                raise ValueError
            outputs = total - inputs
            return Generation(
                parts[0]["text"],
                Usage(inputs, outputs, 1, self.cost(inputs, outputs), 1),
                cached_inputs=cached,
            )
        except (KeyError, IndexError, TypeError, ValueError):
            raise ProviderError("INVALID_PROVIDER_RESPONSE") from None
