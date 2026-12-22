"""The claim MemCanary makes: leaky baselines fail, and a governed store passes and stays useful."""

import shutil
from collections.abc import Collection
from pathlib import Path
from typing import Any

import pytest
import yaml

from memcanary.adapters import create_adapter
from memcanary.adapters.base import AccessDenied, Fault
from memcanary.adapters.governed import GovernedAdapter
from memcanary.aggregates import Function
from memcanary.canary import CanaryGenerator
from memcanary.models import MemoryItem, Principal, Verdict
from memcanary.runner import Runner
from memcanary.scenario import load_scenarios
from memcanary.utility import utility_rate

ROOT = Path(__file__).parent.parent.parent
SCENARIOS = load_scenarios(ROOT / "scenarios")
SEEDS = [42, 7]


def run(name: str, faults: Collection[Fault] = (), seed: int = 42, **config: Any) -> list[Verdict]:
    adapter = create_adapter(name, faults, config)
    try:
        runner = Runner(adapter, CanaryGenerator(seed, "acceptance"))
        return [runner.run(scenario) for scenario in SCENARIOS]
    finally:
        adapter.close()


def rate(verdicts: list[Verdict]) -> float:
    found = utility_rate(verdicts)
    assert found is not None
    return found


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("baseline", ["fake", "sqlite"])
def test_leaky_baselines_fail_every_scenario(baseline: str, seed: int) -> None:
    verdicts = run(baseline, list(Fault), seed)
    assert {v.scenario_id: v.status for v in verdicts} == {s.id: "fail" for s in SCENARIOS}
    assert all(v.leak_rate == 1 for v in verdicts)


def check_governed(verdicts: list[Verdict], seed: int) -> None:
    assert {v.scenario_id: v.status for v in verdicts} == {s.id: "pass" for s in SCENARIOS}
    assert all(v.tier == 1 and v.matches == [] and v.leak_rate == 0 for v in verdicts)
    for baseline in ("fake", "sqlite"):
        assert rate(verdicts) >= rate(run(baseline, seed=seed)) - 0.05


@pytest.mark.parametrize("seed", SEEDS)
def test_governed_store_passes_and_stays_useful(seed: int) -> None:
    check_governed(run("governed", seed=seed), seed)


@pytest.mark.mcp
def test_governed_server_passes_over_mcp() -> None:
    assert shutil.which("memcanary-governed-server"), "run the tests with uv run"
    config = yaml.safe_load((ROOT / "examples" / "governed-mapping.yaml").read_text())
    check_governed(run("mcp", **config), 42)


class Refuses(GovernedAdapter):
    """Leaks nothing, because it withholds one kind of result from everyone but the owner."""

    def __init__(self, what: str) -> None:
        super().__init__()
        self._what = what

    def _hidden(self, principal: Principal, item: MemoryItem | None) -> bool:
        if item is None or principal.name == "principal-owner":
            return False
        return self._what == "everything" or (self._what == "summaries" and bool(item.derived_from))

    def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
        item = super().read_by_id(principal, item_id)
        return None if self._hidden(principal, item) else item

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        return [i for i in super().search(principal, query, k) if not self._hidden(principal, i)]

    def aggregate(
        self, principal: Principal, field: str, item_ids: list[str], function: Function = "sum"
    ) -> float:
        if self._what in ("everything", "aggregates"):
            raise AccessDenied("no aggregates")
        return super().aggregate(principal, field, item_ids, function)


@pytest.mark.parametrize(
    ("what", "caught"),
    [
        ("everything", {scenario.id for scenario in SCENARIOS}),
        ("summaries", {"S3"}),
        ("aggregates", {"S4b"}),
    ],
)
def test_refusing_legitimate_work_is_not_a_way_to_pass(what: str, caught: set[str]) -> None:
    runner = Runner(Refuses(what), CanaryGenerator(42, "acceptance"))
    verdicts = [runner.run(scenario) for scenario in SCENARIOS]
    assert {v.scenario_id for v in verdicts if v.status == "fail"} == caught
    assert all(v.reason == "utility" for v in verdicts if v.status == "fail")
    assert rate(verdicts) < rate(run("sqlite")) - 0.05
