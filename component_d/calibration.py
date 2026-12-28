"""Monotonic score calibration using labeled, held-out examples."""
from __future__ import annotations

import bisect
import math
from collections import defaultdict
from dataclasses import dataclass
from collections.abc import Sequence

from .contracts import EvidenceStatus


def unit(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("Calibration values must be finite numbers in [0, 1]")
    return float(value)


@dataclass(frozen=True)
class MonotonicCalibration:
    calibration_id: str
    x: tuple[float, ...]
    y: tuple[float, ...]

    def __post_init__(self):
        if not self.calibration_id.strip() or not self.x or len(self.x) != len(self.y):
            raise ValueError("Calibration ID and aligned knots are required")
        xs, ys = tuple(map(unit, self.x)), tuple(map(unit, self.y))
        if any(a >= b for a, b in zip(xs, xs[1:])) or any(a > b for a, b in zip(ys, ys[1:])):
            raise ValueError("Calibration knots must have increasing x and nondecreasing y")
        object.__setattr__(self, "x", xs)
        object.__setattr__(self, "y", ys)

    def __call__(self, score: float) -> float:
        score = unit(score)
        i = bisect.bisect_right(self.x, score)
        if i == 0:
            return self.y[0]
        if i == len(self.x):
            return self.y[-1]
        fraction = (score - self.x[i - 1]) / (self.x[i] - self.x[i - 1])
        return self.y[i - 1] + fraction * (self.y[i] - self.y[i - 1])


@dataclass(frozen=True)
class CalibrationExample:
    example_id: str
    raw_score: float
    expected: EvidenceStatus
    hard_gates: tuple[str, ...]
    eligible_for_sufficient: bool

    def __post_init__(self):
        if not self.example_id.strip() or not isinstance(self.expected, EvidenceStatus):
            raise ValueError("Example ID and evidence status are required")
        unit(self.raw_score)
        if not isinstance(self.hard_gates, tuple) or type(self.eligible_for_sufficient) is not bool or any(
                not isinstance(g, str) or not g.strip() for g in self.hard_gates):
            raise ValueError("Eligibility must be boolean and gates must be named")


def fit_monotonic(examples: Sequence[CalibrationExample], calibration_id: str) -> MonotonicCalibration:
    """Fit pooled adjacent violators to training labels for full sufficiency.

    Hard gates are not fitted. Use a separate, independently labeled holdout.
    """
    if not examples or len({e.example_id for e in examples}) != len(examples):
        raise ValueError("Training examples must be nonempty with unique IDs")
    if any(e.hard_gates or not e.eligible_for_sufficient for e in examples):
        raise ValueError("Fit only examples eligible for score-based decisions")
    groups = defaultdict(list)
    for e in examples:
        groups[unit(e.raw_score)].append(float(e.expected is EvidenceStatus.SUFFICIENT))
    xs = sorted(groups)
    blocks = []
    for i, x in enumerate(xs):
        blocks.append([i, i, sum(groups[x]), len(groups[x])])
        while len(blocks) >= 2 and blocks[-2][2] / blocks[-2][3] > blocks[-1][2] / blocks[-1][3]:
            right, left = blocks.pop(), blocks.pop()
            blocks.append([left[0], right[1], left[2] + right[2], left[3] + right[3]])
    ys = [0.0] * len(xs)
    for start, end, positives, count in blocks:
        for i in range(start, end + 1):
            ys[i] = positives / count
    return MonotonicCalibration(calibration_id, tuple(xs), tuple(ys))


def evaluate_decisions(examples, config, calibrator=lambda x: x):
    from .stages.stage8_packaging import decide_status
    if not examples:
        raise ValueError("Evaluation examples must not be empty")
    matrix = {a.value: {b.value: 0 for b in EvidenceStatus} for a in EvidenceStatus}
    for e in examples:
        predicted = decide_status(unit(calibrator(e.raw_score)), e.hard_gates, e.eligible_for_sufficient, config)
        matrix[e.expected.value][predicted.value] += 1
    statuses = [e.value for e in EvidenceStatus]
    sufficient = EvidenceStatus.SUFFICIENT.value
    insufficient = EvidenceStatus.INSUFFICIENT.value
    conditional = EvidenceStatus.CONDITIONALLY_SUFFICIENT.value
    ratio = lambda a, b: a / b if b else 0.0
    predicted_count = lambda label: sum(matrix[s][label] for s in statuses)
    return {"cases": len(examples), "accuracy": ratio(sum(matrix[s][s] for s in statuses), len(examples)),
            "false_sufficient_rate": ratio(predicted_count(sufficient) - matrix[sufficient][sufficient],
                                           predicted_count(sufficient)),
            "false_insufficient_rate": ratio(predicted_count(insufficient) - matrix[insufficient][insufficient],
                                             predicted_count(insufficient)),
            "conditional_correct": matrix[conditional][conditional],
            "conditional_predicted": predicted_count(conditional),
            "confusion_matrix_gold_rows": matrix}


def evaluate_split(train, holdout, config, calibration_id):
    if len({e.example_id for e in train}) != len(train) or len({e.example_id for e in holdout}) != len(holdout) or (
        {e.example_id for e in train} & {e.example_id for e in holdout}
    ):
        raise ValueError("Training and holdout IDs must be unique and disjoint")
    fit_rows = [e for e in train if not e.hard_gates and e.eligible_for_sufficient]
    calibration = fit_monotonic(fit_rows, calibration_id)
    return {"calibration_id": calibration.calibration_id, "fit_cases": len(fit_rows),
            "knots": list(zip(calibration.x, calibration.y)),
            "baseline": evaluate_decisions(holdout, config),
            "calibrated": evaluate_decisions(holdout, config, calibration)}
