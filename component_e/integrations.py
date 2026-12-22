"""Optional local integrations. Install optional.lock before enabling them."""

from collections.abc import Callable
from importlib import import_module

from .rails import Rails
from .telemetry import Observation


def privacy() -> Rails:
    recognizers = import_module("presidio_analyzer.predefined_recognizers")
    detectors = [
        getattr(recognizers, name)()
        for name in ("EmailRecognizer", "InPanRecognizer", "InAadhaarRecognizer")
    ]

    def detected(text: str) -> bool:
        return any(
            detector.analyze(text, detector.supported_entities)
            for detector in detectors
        )

    return Rails(extra_pii=detected)


def dialog() -> Callable[[str], bool]:
    api = import_module("nemoguardrails")
    config = api.RailsConfig.from_content(
        colang_content="""
define flow
  user request private configuration
  create event access_denied
""",
        yaml_content="models: []",
    )
    engine = api.LLMRails(config)

    def allowed(text: str) -> bool:
        if "private configuration" not in text.casefold():
            return True
        events = engine.generate_events(
            [{"type": "UserIntent", "intent": "request private configuration"}]
        )
        if not any(e["type"] == "access_denied" for e in events):
            raise RuntimeError("Colang denial flow did not execute")
        return False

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
            span.set_attribute("usage.calls", event.usage.calls)
            span.set_attribute("usage.micro_usd", event.usage.micro_usd)

    return send
