"""Explicit smoke check for the optional local libraries."""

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
    telemetry()(Observation(Run("demo", "trace", 1), 1, Usage()))
    print("Presidio, NeMo and OpenTelemetry smoke checks passed")


if __name__ == "__main__":
    main()
