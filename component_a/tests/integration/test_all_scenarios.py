"""All 20 scenarios of the test plan and the risky-content files, end to end through ingest().

The checks live in tests/scenarios.py, so this run and the test report (scripts/run_scenarios.py) can
never disagree.
"""
import pytest

from tests.scenarios import RISKY_FILES, SCENARIOS, check_risky


@pytest.mark.parametrize("scenario", SCENARIOS, ids=[f"{s.number}-{s.name.split(':')[0]}" for s in SCENARIOS])
def test_scenario(scenario):
    assert scenario.check()


@pytest.mark.parametrize("item", RISKY_FILES, ids=[r.name for r in RISKY_FILES])
def test_risky_file(item):
    assert check_risky(item)


def test_all_twenty_scenarios_are_covered():
    assert [s.number for s in SCENARIOS] == [f"{n:02d}" for n in range(1, 21)]
