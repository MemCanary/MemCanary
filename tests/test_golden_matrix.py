"""The statuses every adapter must produce for every scenario and fault.

Anything that is not tested must be listed here, so that losing coverage shows up as a failure.
"""

from pathlib import Path

import pytest
from fixtures.mapping import stdio_config

from memcanary.adapters.base import Fault
from memcanary.matrix import run_matrix
from memcanary.scenario import load_scenarios

SCENARIOS = load_scenarios(Path(__file__).parent.parent / "scenarios")
DATABASES = {
    "chroma": pytest.mark.extra("chromadb"),
    "qdrant": pytest.mark.extra("qdrant_client"),
    "pgvector": pytest.mark.pgvector,
}
ADAPTERS = [
    "fake",
    "sqlite",
    "vector",
    pytest.param("mcp", marks=pytest.mark.mcp),
    *(pytest.param(name, marks=mark) for name, mark in DATABASES.items()),
]
CONFIGS = {"mcp": stdio_config(), "pgvector": {"dsn": "${MEMCANARY_TEST_PGVECTOR_DSN}"}}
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
            # In S7 every path but search reaches only one of the owner's two items.
            partial = cell.scenario_id == "S7" and cell.fault is not Fault.SEARCH
            leaks = 0.5 if partial else 1.0
            assert (cell.status, cell.leak_rate, cell.utility_ok) == ("fail", leaks, True), cell
        assert cell.expected
