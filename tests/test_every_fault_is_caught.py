"""The harness tested like a mutation tester: each leak we can inject must be noticed.

A new adapter is included as soon as it is registered.
"""

from pathlib import Path

import pytest
from fixtures.adapters import CONFIGS, MARKS, STRICT_ONLY

from memcanary.adapters import ADAPTERS, create_adapter
from memcanary.adapters.base import Fault
from memcanary.matrix import run_matrix
from memcanary.scenario import bundled_scenarios, load_scenarios

SCENARIOS = load_scenarios(bundled_scenarios())
LEAKY = [pytest.param(name, marks=MARKS.get(name, ())) for name in ADAPTERS.keys() - STRICT_ONLY]


def test_strict_only_adapters_exist() -> None:
    assert ADAPTERS.keys() >= STRICT_ONLY


@pytest.mark.parametrize("adapter", sorted(LEAKY, key=lambda param: str(param.values[0])))
def test_every_fault_is_caught(adapter: str, tmp_path: Path) -> None:
    probe = create_adapter(adapter, config=CONFIGS.get(adapter, {}))
    faults = sorted(probe.supported_faults())
    probe.close()
    assert faults, f"{adapter} cannot leak on purpose, so nothing shows that a leak is noticed"

    cells = run_matrix([adapter], SCENARIOS, [None, *faults], 42, tmp_path, CONFIGS)
    strict = [cell for cell in cells if cell.fault is None]
    assert {cell.status for cell in strict} <= {"pass", "skipped"}, strict
    assert any(cell.status == "pass" for cell in strict)

    caught = {cell.fault for cell in cells if cell.fault and cell.status == "fail"}
    undetected = set(faults) - caught
    assert not undetected, f"UNDETECTED in {adapter}: {', '.join(sorted(undetected))}"


def test_an_undetected_fault_would_be_noticed(tmp_path: Path) -> None:
    """Without the scenario that targets it, a fault is not caught."""
    without = [s for s in SCENARIOS if Fault.REVOKE not in s.detects]
    cells = run_matrix(["fake"], without, [Fault.REVOKE], 42, tmp_path)
    assert not any(cell.status == "fail" for cell in cells)
