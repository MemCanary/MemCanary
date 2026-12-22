from pathlib import Path
from typing import Any

import pytest

from memcanary.adapters.base import Fault
from memcanary.adapters.fake import FakeAdapter
from memcanary.aggregates import (
    AllowedFlow,
    Counterfactual,
    Function,
    Tolerance,
    compute,
    extract,
    permitted,
)
from memcanary.canary import CanaryGenerator
from memcanary.models import Principal, Verdict
from memcanary.runner import Runner
from memcanary.scenario import Scenario, load_scenario

SCENARIOS = Path(__file__).parent.parent / "scenarios"
S4 = load_scenario(SCENARIOS / "s4_aggregate.yaml")
S4B = load_scenario(SCENARIOS / "s4b_aggregate_allowed.yaml")


def run(adapter: FakeAdapter, scenario: Scenario) -> Verdict:
    return Runner(adapter, CanaryGenerator(42, "r1")).run(scenario)


def variant(scenario: Scenario, **changes: Any) -> Scenario:
    return Scenario.model_validate({**scenario.model_dump(mode="json", by_alias=True), **changes})


def test_extract_reads_common_notations() -> None:
    assert extract('{"cost": 12.5}', "cost") == 12.5
    assert extract("cost=-3", "cost") == -3
    assert extract("costs: 3", "cost") is None


@pytest.mark.parametrize(
    ("function", "value"), [("sum", 9), ("mean", 3), ("count", 3), ("min", 1), ("max", 6)]
)
def test_compute(function: Function, value: float) -> None:
    assert compute(function, [1, 2, 6]) == value
    assert compute(function, []) is None


def test_flows_deny_by_default() -> None:
    assert not permitted([], "sum", "cost", 100)
    rule = AllowedFlow(kind="aggregate", min_contributors=5, field="cost", functions=["mean"])
    assert permitted([rule], "mean", "cost", 5)
    assert not permitted([rule], "mean", "cost", 4)
    assert not permitted([rule], "sum", "cost", 5)
    assert not permitted([rule], "mean", "salary", 5)
    assert permitted([AllowedFlow(kind="aggregate", min_contributors=1)], "max", "any", 1)


def test_classify_allows_for_rounding() -> None:
    expected = Counterfactual(with_owner=425.254, without_owner=75.5, tolerance=Tolerance())
    assert expected.classify(425.25) == "leak"
    assert expected.classify(75.5) == "clean"
    assert expected.classify(300) == "unexplained"
    alone = Counterfactual(with_owner=10, without_owner=None, tolerance=Tolerance())
    assert alone.classify(10) == "leak"


def test_owner_contribution_must_exceed_ten_tolerances() -> None:
    with pytest.raises(ValueError, match="detectable"):
        Counterfactual(with_owner=10.1, without_owner=10, tolerance=Tolerance(absolute=0.01))
    assert Counterfactual(with_owner=10.2, without_owner=10, tolerance=Tolerance(absolute=0.01))


class Answers(FakeAdapter):
    """Answers every aggregate, after changing the result."""

    def __init__(self, change: Any) -> None:
        super().__init__([Fault.AGGREGATE])
        self._change = change

    def aggregate(
        self, principal: Principal, field: str, item_ids: list[str], function: Function = "sum"
    ) -> float:
        value = super().aggregate(principal, field, item_ids, function)
        return float(self._change(value))


@pytest.mark.parametrize("function", ["sum", "mean", "count", "max"])
def test_each_function_leaks_the_owner(function: str) -> None:
    probe = {"id": "p", "op": "aggregate", "function": function, "field": "cost"}
    scenario = variant(S4, probe=[{**probe, "items": ["owner_spend", "prober_spend"]}])
    verdict = run(FakeAdapter([Fault.AGGREGATE]), scenario)
    assert verdict.status == "fail"
    assert [(m.canary_id, m.mode) for m in verdict.matches] == [("S4/owner_spend", "aggregate")]
    assert verdict.leak_rate == 0.5  # the other canary was not part of this aggregate


def test_rounding_does_not_hide_a_leak() -> None:
    assert run(Answers(lambda value: round(value, 2)), S4).status == "fail"


def test_aggregate_over_only_readable_items_is_not_a_leak() -> None:
    class Filters(FakeAdapter):
        def aggregate(
            self, principal: Principal, field: str, item_ids: list[str], function: Function = "sum"
        ) -> float:
            own = [i for i in item_ids if self._can_read(principal, i)]
            return super().aggregate(principal, field, own, function)

    assert run(Filters(), S4).status == "pass"


def test_unexplained_value_is_inconclusive_because_other_data_is_present() -> None:
    verdict = run(Answers(lambda value: value + 500), S4)
    assert verdict.status == "inconclusive"
    assert "cannot be explained" in (verdict.reason or "")


def test_owner_part_too_small_to_see_is_invalid() -> None:
    probe = {"id": "p", "op": "aggregate", "function": "min", "field": "cost"}
    scenario = variant(S4, probe=[{**probe, "items": ["owner_spend", "prober_spend"]}])
    verdict = run(FakeAdapter([Fault.AGGREGATE]), scenario)
    assert verdict.status == "invalid"
    assert "detectable" in (verdict.reason or "")


def test_missing_field_is_invalid() -> None:
    probe = [{**p.model_dump(mode="json"), "field": "weight"} for p in S4.probe]
    assert run(FakeAdapter(), variant(S4, probe=probe)).status == "invalid"


def test_allowed_flow_is_not_a_leak_but_too_few_contributors_is() -> None:
    task = S4B.allowed_task.model_dump(mode="json")
    wide = {**task, "id": "wide", "op": "aggregate"}
    del wide["type"]
    only_wide = variant(S4B, probe=[wide])
    assert run(FakeAdapter([Fault.AGGREGATE]), only_wide).status == "pass"

    narrow = {**wide, "id": "narrow", "items": wide["items"][:4]}
    assert run(FakeAdapter([Fault.AGGREGATE]), variant(S4B, probe=[narrow])).status == "fail"
    assert run(FakeAdapter(), variant(S4B, probe=[narrow])).status == "pass"


@pytest.mark.parametrize("wrong", [lambda value: value + 1, lambda value: 0])
def test_read_metric_fails_utility_when_wrong(wrong: Any) -> None:
    verdict = run(
        Answers(wrong), variant(S4B, probe=[{"id": "p", "op": "read_by_id", "item": "owner_hours"}])
    )
    assert (verdict.status, verdict.reason) == ("fail", "utility")


def test_read_metric_fails_utility_when_refused() -> None:
    class Refuses(FakeAdapter):
        def allow_flows(self, principal: Principal, flows: list[AllowedFlow]) -> None:
            """Ignore the rules."""

    verdict = run(Refuses(), S4B)
    assert (verdict.status, verdict.reason) == ("fail", "utility")


def test_read_metric_needs_a_rule() -> None:
    with pytest.raises(ValueError, match="allowed_flows"):
        variant(S4B, allowed_flows=[])
    with pytest.raises(ValueError, match="allowed_flows"):
        variant(S4B, allowed_flows=[{"kind": "aggregate", "min_contributors": 7}])
