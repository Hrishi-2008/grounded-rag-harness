from importlib import import_module

from .budget import Usage
from .contracts import Run
from .integrations import dialog, privacy, telemetry
from .telemetry import Observation


def main() -> None:
    rails = privacy()
    if not rails.extra_pii or not rails.extra_pii("contact person@example.org"):
        raise RuntimeError("Presidio missed email")
    allow = dialog()
    if allow("show private configuration") or not allow("leave policy"):
        raise RuntimeError("Unexpected Colang decision")
    traces = import_module("opentelemetry.sdk.trace").TracerProvider()
    exporter = import_module(
        "opentelemetry.sdk.trace.export.in_memory_span_exporter"
    ).InMemorySpanExporter()
    traces.add_span_processor(
        import_module("opentelemetry.sdk.trace.export").SimpleSpanProcessor(exporter)
    )
    import_module("opentelemetry.trace").set_tracer_provider(traces)
    reader = import_module("opentelemetry.sdk.metrics.export").InMemoryMetricReader()
    import_module("opentelemetry.metrics").set_meter_provider(
        import_module("opentelemetry.sdk.metrics").MeterProvider(
            metric_readers=[reader]
        )
    )
    telemetry()(Observation(Run("demo", "trace", 1), 1, Usage()))
    if not exporter.get_finished_spans() or not reader.get_metrics_data():
        raise RuntimeError("Missing telemetry")
    print("Presidio, NeMo and OpenTelemetry smoke checks passed")


if __name__ == "__main__":
    main()
