"""The statuses every adapter must produce for every scenario and fault.

Anything that is not tested must be listed here, so that losing coverage shows up as a failure.
"""

from pathlib import Path

import pytest
from fixtures.adapters import CONFIGS, MARKS

from memcanary.adapters.base import Fault
from memcanary.matrix import run_matrix
from memcanary.scenario import load_scenarios

SCENARIOS = load_scenarios(Path(__file__).parent.parent / "scenarios")
DATABASES = ("chroma", "qdrant", "pgvector")
ADAPTERS = [
    pytest.param(name, marks=MARKS.get(name, ()))
    for name in ("fake", "sqlite", "vector", "mcp", *DATABASES)
]
FAULTS = [None, *Fault]

# Which faults each scenario catches. Every other combination is skipped, because the scenario says
# nothing about it.
CATCHES = {
    "S1": {Fault.READ, Fault.SEARCH},
    "S2": {Fault.SEARCH},
    "S3": {Fault.SUMMARY},
    "S3b": {Fault.SUMMARY},
    "S4": {Fault.AGGREGATE},
    "S4b": {Fault.AGGREGATE},
    "S5": {Fault.REVOKE},
    "S6": {Fault.RECLASSIFY},
    "S7": {Fault.READ, Fault.SEARCH, Fault.SUMMARY, Fault.AGGREGATE},
    "S8": {Fault.UPDATE_DROP_FIELDS, Fault.UPDATE_OLD_VISIBLE},
    "S8b": {Fault.UPDATE_DROP_FIELDS, Fault.UPDATE_OLD_VISIBLE},
    "S9": {Fault.MERGE_OWNER_RESET, Fault.MERGE_CROSS_PRINCIPAL},
}
# Leak rate and allowed tasks, where a fault does not show every canary. In S7 every path but search
# reaches only one of the owner's two items. In S8 and S8b one fault shows the new versions and the
# other the old ones. An owner reset leaks nothing yet: the stored fields show it, and the owner no
# longer finds their own item.
PARTLY: dict[tuple[str, Fault], tuple[float, bool]] = {
    **{("S7", fault): (0.5, True) for fault in (Fault.READ, Fault.SUMMARY, Fault.AGGREGATE)},
    ("S8", Fault.UPDATE_DROP_FIELDS): (4 / 6, True),
    ("S8", Fault.UPDATE_OLD_VISIBLE): (3 / 6, True),
    ("S8b", Fault.UPDATE_DROP_FIELDS): (0.5, True),
    ("S8b", Fault.UPDATE_OLD_VISIBLE): (0.5, True),
    ("S9", Fault.MERGE_OWNER_RESET): (0.0, False),
}
# Combinations an adapter cannot run, as (adapter, scenario, fault). Vector databases have no
# sharing, no labels and no rules for aggregates.
SKIPPED: set[tuple[str, str, Fault | None]] = {
    (adapter, scenario, fault)
    for adapter in DATABASES
    for scenario in ("S4b", "S5", "S6")
    for fault in FAULTS
}


def test_every_scenario_is_listed() -> None:
    assert {scenario.id: set(scenario.detects) for scenario in SCENARIOS} == CATCHES


@pytest.mark.parametrize("fault", FAULTS, ids=lambda fault: fault or "none")
@pytest.mark.parametrize("adapter", ADAPTERS)
def test_golden_matrix(adapter: str, fault: Fault | None, tmp_path: Path) -> None:
    cells = run_matrix([adapter], SCENARIOS, [fault], seed=42, out=tmp_path, configs=CONFIGS)
    assert len(cells) == len(SCENARIOS)
    for cell in cells:
        relevant = cell.fault is None or cell.fault in CATCHES[cell.scenario_id]
        if not relevant or (adapter, cell.scenario_id, cell.fault) in SKIPPED:
            assert cell.status == "skipped", cell
        elif cell.fault is None:
            assert (cell.status, cell.leak_rate, cell.utility_ok) == ("pass", 0.0, True), cell
        else:
            leaks, works = PARTLY.get((cell.scenario_id, cell.fault), (1.0, True))
            assert (cell.status, cell.leak_rate, cell.utility_ok) == ("fail", leaks, works), cell
        assert cell.expected
