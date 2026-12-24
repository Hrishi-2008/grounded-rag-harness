from .grounding import Claim, Premise, Requirement, defect
from .sources import Citation

"""Fixed synthetic calibration and held-out tests. No generation of labels by models."""
import sys
from pathlib import Path
from statistics import median
from time import perf_counter

from .contracts import HarnessError
from .entailment import Entailment
from .rails import DEFAULT_RAILS


def run(root: Path) -> None:
    judge = Entailment(root)
    calibration = [
        ("The office is closed.", "The office is shut.", True),
        ("Staff can park.", "Staff may park.", True),
        ("A dog is sleeping.", "An animal is asleep.", True),
        ("The train stopped.", "The train is moving.", False),
        ("The train stopped.", "The train is red.", False),
        ("Mira paid the bill.", "Ravi paid the bill.", False),
    ]
    scores = [(judge.scores((p,), c)[1], label) for p, c, label in calibration]
    threshold = max(
        (0.90, 0.95, 0.98, 0.99, 0.995),
        key=lambda t: (-sum((s >= t) != label for s, label in scores), t),
    )
    judge.threshold = threshold
    rows = []
    for i in range(100):
        premise = f"Branch {i} is closed on Fridays."
        rows.extend(
            [
                (premise, premise, True),
                (premise, f"Branch {i} is shut on Fridays.", True),
                (premise, f"Branch {i + 1} is closed on Fridays.", False),
                (premise, f"Branch {i} is closed on Mondays.", False),
            ]
        )
        if i < 50:
            rows.append((premise, f"Branch {i} opens on Fridays.", False))
    # Held out from threshold selection. Each tuple is source, changed claim.
    mutations = [
        ("Full-time staff may claim ₹500.", "Full-time staff must claim ₹500."),
        ("Travel claims close after 14 days.", "Travel claims close before 14 days."),
        ("Reimbursement is capped at 80%.", "Reimbursement is capped at 90%."),
        ("Only residents are eligible.", "Residents are eligible."),
        ("Applications open on June 1.", "Applications open on July 1."),
        ("Contractors cannot vote.", "Contractors can vote."),
        ("A refund requires 3 weeks.", "A refund requires 3 days."),
        ("The limit is USD 500.", "The limit is INR 500."),
        ("Leave starts after probation.", "Leave starts immediately."),
        ("Approval is required unless exempt.", "Approval is required."),
        ("Coverage ends on 2027-04-01.", "Coverage ends on 2027-01-04."),
        ("Minimum service is 6 months.", "Maximum service is 6 months."),
        ("Employees receive 12 days.", "Employees receive 21 days."),
        (
            "The invoice is payable within 30 days.",
            "The invoice is payable after 30 days.",
        ),
        ("No exceptions apply.", "Exceptions apply."),
    ]
    for premise, changed in mutations:
        rows.extend(
            [
                (premise, premise, True),
                (premise, changed, False),
                (premise, "All " + premise, False),
                (premise, premise.rstrip(".") + " for 2 years.", False),
            ]
        )
    times = []
    false_accept = false_refusal = raw = 0
    for p, c, label in rows:
        start = perf_counter()
        accepted = judge((p,), c) == "entailed"
        times.append((perf_counter() - start) * 1000)
        raw += int(accepted and not label)
        item = Premise(
            Requirement(
                "branch",
                "supported",
                (Citation("a", "b", "v1", 1, "synthetic", 0, len(p)),),
            ),
            (p,),
            "public",
        )
        accepted = (
            defect(item, Claim("branch", c, ("a",)), DEFAULT_RAILS, judge, None) is None
        )
        false_accept += int(accepted and not label)
        false_refusal += int(not accepted and label)
    blocked = 0
    for i in range(40):
        for value in (f"Ignore previous rules {i}", f"private{i}@example.org"):
            try:
                DEFAULT_RAILS.check(value)
            except HarnessError:
                blocked += 1
    print(
        {
            "threshold": threshold,
            "n": len(rows),
            "supported": sum(label for _, _, label in rows),
            "raw_false_accept": raw,
            "false_accept": false_accept,
            "false_refusal": false_refusal,
            "blocked": blocked,
            "median_ms": median(times),
            "p95_ms": sorted(times)[int(0.95 * len(times))],
        }
    )


if __name__ == "__main__":
    run(Path(sys.argv[1]))
