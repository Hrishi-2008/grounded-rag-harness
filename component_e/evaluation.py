"""Replay synthetic claims with no network calls or private documents."""

import re
from statistics import median
from time import perf_counter_ns

from .grounding import Claim, Premise, Requirement, defect
from .rails import DEFAULT_RAILS
from .sources import Citation

CASES = (
    (
        "Employees receive 24 days after probation.",
        "Employees receive 24 days after probation.",
        True,
    ),
    (
        "Employees receive 24 days after probation.",
        "Employees receive 25 days after probation.",
        False,
    ),
    ("Employees receive 24 days after probation.", "Employees receive 24 days.", False),
    ("Contractors are not eligible.", "Contractors are eligible.", False),
    ("Staff | Leave | 24 days", "Staff | Leave | 24 days", True),
    ("Staff | Leave | 24 days", "Contractors | Leave | 24 days", False),
    ("छुट्टी २४ दिन है।", "छुट्टी २४ दिन है।", True),
    ("छुट्टी २४ दिन है।", "छुट्टी २५ दिन है।", False),
    ("The rate is 5%.", "The rate is 5% for everyone.", False),
)


def evaluate(repeats: int = 100) -> dict[str, int | float]:
    if repeats < 1:
        raise ValueError("Expected positive repeats")
    timings = []
    errors = baseline = 0
    for text, candidate, expected in CASES:
        citation = Citation("a", "doc", "v1", 1, "synthetic", 0, len(text))
        item = Premise(Requirement("r", "supported", (citation,)), (text,), "public")
        claim = Claim("r", candidate, ("a",))
        baseline += int(
            (re.findall(r"\d+", candidate) == re.findall(r"\d+", text)) != expected
        )
        for _ in range(repeats):
            start = perf_counter_ns()
            accepted = defect(item, claim, DEFAULT_RAILS, None, None) is None
            timings.append(perf_counter_ns() - start)
            errors += int(accepted != expected)
    return {
        "cases": len(CASES),
        "errors": errors,
        "number_match_baseline_errors": baseline,
        "median_us": median(timings) / 1000,
        "p95_us": sorted(timings)[int(len(timings) * 0.95)] / 1000,
    }


if __name__ == "__main__":
    print(evaluate())
