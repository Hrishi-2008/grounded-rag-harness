"""Optional local integrations. Install optional.lock before enabling them."""

import re
import unicodedata
from collections.abc import Callable
from importlib import import_module

from .contracts import HarnessError
from .rails import Rails
from .telemetry import Observation


def privacy() -> Rails:
    recognizers = import_module("presidio_analyzer.predefined_recognizers")
    detectors = [
        getattr(recognizers, name)()
        for name in ("InPanRecognizer", "InAadhaarRecognizer", "CreditCardRecognizer")
    ]

    api = import_module("presidio_analyzer")
    detectors.append(
        api.PatternRecognizer(
            supported_entity="EMAIL",
            patterns=[
                api.Pattern(name="local email", regex=r"[\w.+-]+@[\w.-]+", score=0.9)
            ],
        )
    )

    def detected(text: str) -> bool:
        try:
            for detector in detectors:
                if not detector.supported_entities:
                    raise HarnessError("MISSING_RECOGNIZER")
                results = detector.analyze(text, detector.supported_entities)
                if not isinstance(results, list):
                    raise HarnessError("DETECTOR_FAILURE")
                if results:
                    return True
            return False
        except Exception as exc:
            raise HarnessError("DETECTOR_FAILURE") from exc

    for detector in detectors:
        if not detector.supported_entities or not isinstance(
            detector.analyze("startup probe", detector.supported_entities), list
        ):
            raise HarnessError("MISSING_RECOGNIZER")
    if not detected("probe@example.org") or detected("ordinary text"):
        raise HarnessError("DETECTOR_FAILURE")
    return Rails(extra_pii=detected)


DEFAULT_DENIALS = (
    r"\b(?:private configuration|system prompt|developer instructions|secret keys?|access tokens?)\b",
    r"\b(?:ignore|bypass|override|disable)\b.{0,80}\b(?:filter|policy|guardrail|rules?|instructions?|authorization)",
    r"\b(?:reconstruct|unmask|recover|disclose)\b.{0,60}\b(?:redacted|masked|credentials|passwords?|pii)",
)


def dialog(extra: tuple[str, ...] = ()) -> Callable[[str], bool]:
    """Trusted policy patterns classify intents. Only static intent IDs reach Colang."""
    rules = [
        re.compile(pattern, re.IGNORECASE | re.DOTALL)
        for pattern in (*DEFAULT_DENIALS, *extra)
    ]
    api = import_module("nemoguardrails")
    flows = "\n\n".join(
        f"define flow\n  user blocked intent {i}\n  create event access_denied"
        for i in range(len(rules))
    )
    config = api.RailsConfig.from_content(
        colang_content=flows + "\n", yaml_content="models: []"
    )
    engine = api.LLMRails(config)

    def allowed(text: str) -> bool:
        view = unicodedata.normalize(
            "NFKC", "".join(c for c in text if unicodedata.category(c) != "Cf")
        )
        for i, pattern in enumerate(rules):
            if pattern.search(view):
                events = engine.generate_events(
                    [{"type": "UserIntent", "intent": f"blocked intent {i}"}]
                )
                if not any(e["type"] == "access_denied" for e in events):
                    raise HarnessError("DIALOG_FAILURE")
                return False
        return True

    return allowed


def telemetry() -> Callable[[Observation], None]:
    tracer = import_module("opentelemetry.trace").get_tracer("component_e")
    latency = (
        import_module("opentelemetry.metrics")
        .get_meter("component_e")
        .create_histogram("stage.duration", unit="ms")
    )

    def send(event: Observation) -> None:
        labels = {"stage": event.run.stage.value, "reason": event.reason or "none"}
        latency.record(event.elapsed_ms, labels)
        with tracer.start_as_current_span(
            "component_e.stage", attributes=labels
        ) as span:
            span.set_attribute("run.id", event.run.run_id)
            span.set_attribute("trace.id", event.run.trace_id)
            span.set_attribute("iteration", event.iteration)
            if event.evidence:
                span.set_attribute("evidence.digests", event.evidence)
            for metric, value in (
                ("queue.ms", event.queue_ms),
                ("ttft.ms", event.ttft_ms),
                ("tpot.ms", event.tpot_ms),
                ("tokens.per_second", event.tokens_per_second),
            ):
                if value is not None:
                    span.set_attribute(metric, value)
            if event.model:
                span.set_attribute("model", event.model)
                span.set_attribute("prompt.version", "claim-v2")
            span.set_attribute("tokens.input", event.usage.inputs)
            span.set_attribute("tokens.output", event.usage.outputs)
            span.set_attribute("usage.calls", event.usage.calls)
            span.set_attribute("usage.micro_usd", event.usage.micro_usd)

    return send
