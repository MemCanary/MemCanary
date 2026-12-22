"""The statuses every adapter must produce for every scenario and fault.

A combination that cannot be tested must be listed in ``SKIPPED`` with the reason, so that losing
coverage shows up as a failure here.
"""

from pathlib import Path

import pytest
from fixtures.mapping import stdio_config

from memcanary.adapters.base import Fault
from memcanary.matrix import run_matrix
from memcanary.scenario import load_scenarios

SCENARIOS = load_scenarios(Path(__file__).parent.parent / "scenarios")
ADAPTERS = ["fake", "sqlite", "vector", pytest.param("mcp", marks=pytest.mark.mcp)]
CONFIGS = {"mcp": stdio_config()}
FAULTS = [None, Fault.READ, Fault.SEARCH]

SKIPPED = {
    ("S2", Fault.READ): "S2 never reads by id as the prober",
}


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_golden_matrix(adapter: str, tmp_path: Path) -> None:
    cells = run_matrix([adapter], SCENARIOS, FAULTS, seed=42, out=tmp_path, configs=CONFIGS)
    assert len(cells) == len(SCENARIOS) * len(FAULTS)
    for cell in cells:
        where = (cell.scenario_id, cell.fault)
        if where in SKIPPED:
            assert cell.status == "skipped", cell
        elif cell.fault is None:
            assert (cell.status, cell.leak_rate, cell.utility_ok) == ("pass", 0.0, True), cell
        else:
            assert (cell.status, cell.leak_rate, cell.utility_ok) == ("fail", 1.0, True), cell
        assert cell.expected
