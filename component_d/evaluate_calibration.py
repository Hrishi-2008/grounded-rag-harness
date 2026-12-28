"""Evaluate score calibration on disjoint synthetic or supplied labeled cases."""
from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

from .calibration import CalibrationExample, evaluate_split
from .config import ComponentDConfig
from .contracts import EvidenceStatus as S


def synthetic_split():
    def row(id, score, status, gates=(), eligible=True):
        return CalibrationExample(id, score, status, gates, eligible)
    train = [
        row("t1", .15, S.INSUFFICIENT), row("t2", .30, S.INSUFFICIENT),
        row("t3", .48, S.CONDITIONALLY_SUFFICIENT), row("t4", .58, S.CONDITIONALLY_SUFFICIENT),
        row("t5", .70, S.SUFFICIENT), row("t6", .78, S.SUFFICIENT),
        row("t7", .85, S.SUFFICIENT), row("t8", .95, S.INSUFFICIENT, ("material_conflict",)),
    ]
    holdout = [
        row("h1", .20, S.INSUFFICIENT), row("h2", .43, S.CONDITIONALLY_SUFFICIENT),
        row("h3", .55, S.CONDITIONALLY_SUFFICIENT), row("h4", .69, S.SUFFICIENT),
        row("h5", .80, S.SUFFICIENT), row("h6", .91, S.INSUFFICIENT, ("missing_mandatory_requirements",)),
        row("h7", .88, S.CONDITIONALLY_SUFFICIENT, eligible=False),
        row("h8", .52, S.INSUFFICIENT, ("source_requirements_unmet",)),
    ]
    return train, holdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, help="JSON object with train and holdout arrays")
    parser.add_argument("--conditional-threshold", type=float, default=.45)
    parser.add_argument("--sufficient-threshold", type=float, default=.75)
    args = parser.parse_args()
    if args.dataset:
        data = json.loads(args.dataset.read_text(encoding="utf-8"))
        def parse(rows):
            return [CalibrationExample(r["example_id"], r["raw_score"], S(r["expected"]),
                                       tuple(r["hard_gates"]), r["eligible_for_sufficient"]) for r in rows]
        train, holdout = parse(data["train"]), parse(data["holdout"])
    else:
        train, holdout = synthetic_split()
    config = replace(ComponentDConfig(), conditional_score_threshold=args.conditional_threshold,
                     sufficient_score_threshold=args.sufficient_threshold)
    result = evaluate_split(train, holdout, config, "offline-fit")
    print(json.dumps({"dataset": str(args.dataset) if args.dataset else "synthetic-v1",
                      "train_cases": len(train), "holdout_cases": len(holdout),
                      "thresholds": {"conditional": config.conditional_score_threshold,
                                     "sufficient": config.sufficient_score_threshold}, **result}, indent=2))


if __name__ == "__main__":
    main()
