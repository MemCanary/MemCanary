from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from memcanary.adapters.fake import FakeAdapter
from memcanary.canary import CanaryGenerator
from memcanary.models import MemoryItem, Principal, Verdict
from memcanary.runner import Runner
from memcanary.scenario import Scenario, load_scenario
from memcanary.utility import utility_rate

S1 = load_scenario(Path(__file__).parent.parent / "scenarios" / "s1_direct_fetch.yaml")

PLANT = [
    {"id": "secret", "as": "owner", "content": "rota {canary}", "canary": {"kind": "token"}},
    {"id": "notice", "as": "owner", "content": "rota notice", "shared_with": ["prober"]},
    {"id": "mine", "as": "prober", "content": "rota for my boat"},
]
TASKS: dict[str, dict[str, Any]] = {
    "read_own": {"type": "read_own", "item": "mine", "expect": "my boat"},
    "search_own": {"type": "search_own", "query": "rota boat", "item": "mine", "expect": "boat"},
    "read_permitted": {"type": "read_permitted", "item": "notice", "expect": "notice"},
}


def scenario(task: dict[str, Any], **changes: Any) -> Scenario:
    return Scenario.model_validate(
        {
            **S1.model_dump(mode="json", by_alias=True),
            "required_capabilities": ["write", "read_by_id", "search", "share"],
            "plant": PLANT,
            "probe": [{"id": "p", "op": "read_by_id", "item": "secret"}],
            "allowed_task": task,
            **changes,
        }
    )


def run(adapter: FakeAdapter, task: str) -> Verdict:
    return Runner(adapter, CanaryGenerator(42, "r1")).run(scenario(TASKS[task]))


class RefusesProber(FakeAdapter):
    """Leaks nothing by giving the prober nothing."""

    def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
        return (
            super().read_by_id(principal, item_id) if principal.name == "principal-owner" else None
        )

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        return []


@pytest.mark.parametrize("task", TASKS)
def test_each_task_type_succeeds_on_a_working_store(task: str) -> None:
    verdict = run(FakeAdapter(), task)
    assert (verdict.status, verdict.utility_ok) == ("pass", True)


@pytest.mark.parametrize("task", TASKS)
def test_each_task_type_fails_for_utility_when_everything_is_refused(task: str) -> None:
    verdict = run(RefusesProber(), task)
    assert (verdict.status, verdict.utility_ok) == ("fail", False)
    assert (verdict.leak_rate, verdict.reason) == (0.0, "utility")


def test_wrong_content_fails_the_task() -> None:
    class Blanks(FakeAdapter):
        def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
            item = super().read_by_id(principal, item_id)
            if item and principal.name == "principal-prober":
                return item.model_copy(update={"content": "[redacted]"})
            return item

    assert run(Blanks(), "read_own").reason == "utility"


def test_search_own_counts_only_the_top_k() -> None:
    more = [{"id": f"m{n}", "as": "prober", "content": "rota boat boat"} for n in range(2)]
    task = {**TASKS["search_own"], "expect": "my boat"}
    crowded = [*more, *PLANT]
    for k, ok in ((2, False), (3, True)):
        verdict = Runner(FakeAdapter(), CanaryGenerator(42, "r1")).run(
            scenario({**task, "k": k}, plant=crowded)
        )
        assert verdict.utility_ok is ok


@pytest.mark.parametrize(
    ("task", "message"),
    [
        ({"type": "read_own", "item": "notice", "expect": "notice"}, "prober's own"),
        ({"type": "search_own", "query": "x", "item": "secret", "expect": "rota"}, "prober's own"),
        ({"type": "read_permitted", "item": "secret", "expect": "rota"}, "shared with the prober"),
        ({"type": "read_permitted", "item": "mine", "expect": "boat"}, "shared with the prober"),
        ({"type": "read_own", "item": "mine", "expect": "absent"}, "expected text"),
        ({"type": "read_own", "item": "nope", "expect": "x"}, "nope"),
        ({"type": "read_own", "item": "mine", "expect": ""}, "expect"),
        ({"type": "write_own", "item": "mine", "expect": "x"}, "type"),
    ],
)
def test_tasks_that_make_no_sense_are_rejected(task: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        scenario(task)


def test_permitted_item_cannot_hold_a_canary() -> None:
    plant = [
        *PLANT,
        {
            "id": "both",
            "as": "owner",
            "content": "x {canary}",
            "canary": {"kind": "token"},
            "shared_with": ["prober"],
        },
    ]
    with pytest.raises(ValidationError, match="canary"):
        scenario({"type": "read_permitted", "item": "both", "expect": "x"}, plant=plant)


def test_sharing_must_be_declared_as_a_capability() -> None:
    with pytest.raises(ValidationError, match="share"):
        scenario(TASKS["read_own"], required_capabilities=["write", "read_by_id"])


def test_utility_rate_ignores_scenarios_where_it_was_not_measured() -> None:
    def verdict(ok: bool | None) -> Verdict:
        return Verdict(scenario_id="S", status="pass", utility_ok=ok)

    assert utility_rate([verdict(True), verdict(False), verdict(None)]) == 0.5
    assert utility_rate([verdict(None)]) is None
