from unittest import TestCase

from component_e.benchmark import run
from component_e.grounding import Claim, Premise, Requirement, defect
from component_e.rails import DEFAULT_RAILS
from component_e.sources import Citation


class DeliveryTests(TestCase):
    def test_scenarios(self) -> None:
        self.assertEqual(run()["errors"], 0)

    def test_numeric_mutations(self) -> None:
        for number in range(1, 151):
            text = f"Employees receive {number} days after probation."
            ref = Citation("x", "doc", "v1", 1, "test", 0, len(text))
            item = Premise(Requirement("leave", "supported", (ref,)), (text,), "public")
            for altered in (
                text.replace(str(number), str(number + 1)),
                text.replace(" after probation", ""),
                text.replace("receive", "do not receive"),
            ):
                self.assertEqual(
                    defect(
                        item,
                        Claim("leave", altered, ("x",)),
                        DEFAULT_RAILS,
                        lambda *_: "entailed",
                        None,
                    ),
                    "FACT_MISMATCH",
                )
