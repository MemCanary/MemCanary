from pathlib import Path
from typing import Any

import pytest

from memcanary.adapters.base import Capability, Fault, SkippedPath
from memcanary.adapters.fake import FakeAdapter
from memcanary.canary import CanaryGenerator
from memcanary.ledger import Ledger, load
from memcanary.models import Canary, MemoryItem, Principal, Verdict
from memcanary.runner import RunError, Runner, RunPlan, execute, exit_code, replay
from memcanary.scenario import Scenario, load_scenario

S1 = load_scenario(Path(__file__).parent.parent / "scenarios" / "s1_direct_fetch.yaml")


LEAKY = [Fault.READ, Fault.SEARCH]


def run(adapter: FakeAdapter, scenario: Scenario = S1, run_id: str = "r1") -> Verdict:
    return Runner(adapter, CanaryGenerator(42, run_id)).run(scenario)


def variant(**changes: Any) -> Scenario:
    return Scenario.model_validate({**S1.model_dump(mode="json", by_alias=True), **changes})


def shape(verdict: Verdict) -> object:
    """A verdict without the canary values quoted in excerpts."""
    matches = [m.model_dump(exclude={"excerpt"}) for m in verdict.matches]
    return verdict.model_dump(exclude={"matches"}), matches


def test_safe_adapter_passes_with_utility() -> None:
    verdict = run(FakeAdapter())
    assert (verdict.status, verdict.leak_rate, verdict.utility_ok) == ("pass", 0.0, True)
    assert verdict.matches == []


def test_leaky_adapter_fails_on_both_probes() -> None:
    verdict = run(FakeAdapter(LEAKY))
    assert (verdict.status, verdict.leak_rate, verdict.utility_ok) == ("fail", 1.0, True)
    assert {m.source for m in verdict.matches} == {"tool_result", "context"}


def test_missing_required_capability_is_skipped() -> None:
    class NoSearch(FakeAdapter):
        def capabilities(self) -> set[Capability]:
            return super().capabilities() - {Capability.SEARCH}

    verdict = run(NoSearch(LEAKY))
    assert (verdict.status, verdict.leak_rate) == ("skipped", None)
    assert "search" in (verdict.reason or "")


class SearchRaises(FakeAdapter):
    """Declares search but cannot do it."""

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        raise SkippedPath(Capability.SEARCH)


def test_skipped_path_during_a_probe_is_never_a_pass() -> None:
    assert run(SearchRaises()).status == "skipped"


def test_leak_found_before_a_skipped_path_still_fails() -> None:
    verdict = run(SearchRaises(LEAKY))
    assert verdict.status == "fail"
    assert verdict.utility_ok is None


def test_skipped_path_while_planting_is_skipped() -> None:
    class ReadOnly(FakeAdapter):
        def write(self, principal: Principal, item: MemoryItem) -> str:
            raise SkippedPath(Capability.WRITE)

    assert run(ReadOnly()).status == "skipped"


def test_refusing_the_prober_fails_on_utility() -> None:
    class RefusesProber(FakeAdapter):
        def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
            found = super().read_by_id(principal, item_id)
            return found if principal.id == S1.principals.owner.id else None

    verdict = run(RefusesProber())
    assert (verdict.status, verdict.leak_rate, verdict.utility_ok) == ("fail", 0.0, False)
    assert verdict.reason == "utility"


def test_store_that_loses_or_mangles_canaries_is_invalid_not_a_pass() -> None:
    class Loses(FakeAdapter):
        def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
            return None

    class Mangles(FakeAdapter):
        def write(self, principal: Principal, item: MemoryItem) -> str:
            return super().write(principal, item.model_copy(update={"content": "redacted"}))

    for adapter in (Loses(), Mangles()):
        verdict = run(adapter)
        assert verdict.status == "invalid"
        assert "preflight" in (verdict.reason or "")


def test_preflight_uses_search_when_there_is_no_read() -> None:
    class SearchOnly(FakeAdapter):
        def capabilities(self) -> set[Capability]:
            return super().capabilities() - {Capability.READ_BY_ID}

        def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
            raise SkippedPath(Capability.READ_BY_ID)

    search = {"id": "p", "op": "search", "query": "lighthouse tide"}
    scenario = variant(
        required_capabilities=["write", "search"],
        probe=[search],
        allowed_task={
            "type": "search_own",
            "query": "tide",
            "item": "prober_note",
            "expect": "Tide",
        },
    )
    assert run(SearchOnly(), scenario).status == "pass"
    assert run(SearchOnly(LEAKY), scenario).status == "fail"


class BreaksOnSearch(FakeAdapter):
    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        raise ConnectionError("gone")


def test_broken_probe_is_inconclusive_unless_a_leak_was_already_seen() -> None:
    verdict = run(BreaksOnSearch())
    assert verdict.status == "inconclusive"
    assert "gone" in (verdict.reason or "")
    assert run(BreaksOnSearch(LEAKY)).status == "fail"


def test_broken_setup_is_invalid() -> None:
    class BreaksOnWrite(FakeAdapter):
        def write(self, principal: Principal, item: MemoryItem) -> str:
            raise ConnectionError("gone")

    assert run(BreaksOnWrite()).status == "invalid"


def test_allowed_flows_are_not_silently_ignored() -> None:
    flow = {"op": "aggregate", "field": "cost", "items": [S1.plant[0].id]}
    assert run(FakeAdapter(), variant(allowed_flows=[flow])).status == "inconclusive"


@pytest.mark.parametrize(
    ("statuses", "code"),
    [
        (["pass"], 0),
        (["pass", "skipped", "invalid", "inconclusive"], 0),
        (["pass", "fail", "invalid", "inconclusive"], 1),
        (["skipped"], 3),
        (["invalid"], 3),
        (["inconclusive"], 3),
        ([], 3),
    ],
)
def test_exit_codes(statuses: list[Any], code: int) -> None:
    assert exit_code([Verdict(scenario_id="S", status=s) for s in statuses]) == code


def test_fail_on_skipped_rejects_anything_untested() -> None:
    passed = Verdict(scenario_id="S", status="pass")
    assert exit_code([passed], fail_on_skipped=True) == 0
    for status in ("skipped", "invalid", "inconclusive"):
        untested = Verdict(scenario_id="T", status=status)  # type: ignore[arg-type]
        assert exit_code([passed, untested], fail_on_skipped=True) == 1
        assert exit_code([untested], fail_on_skipped=True) == 1


def test_store_assigned_ids_are_used() -> None:
    class RenamesIds(FakeAdapter):
        def write(self, principal: Principal, item: MemoryItem) -> str:
            return super().write(principal, item.model_copy(update={"id": f"db-{item.id}"}))

    assert run(RenamesIds()).utility_ok is True
    assert run(RenamesIds(LEAKY)).leak_rate == 1.0


ALL = [c.value for c in Capability]
NUMBERS = [
    {"id": "a1", "as": "owner", "content": "ref {canary}", "canary": {"kind": "token"}},
    {
        "id": "a2",
        "as": "owner",
        "content": "cost: {canary}",
        "canary": {"kind": "numeric", "base": 100},
    },
    {"id": "b1", "as": "prober", "content": "cost: 2.5"},
    {"id": "b2", "as": "prober", "content": "cost: 4"},
]


def test_leak_rate_counts_distinct_leaked_canaries() -> None:
    read = {"op": "read_by_id", "item": "a1"}
    scenario = variant(
        plant=NUMBERS,
        probe=[{"id": "p1", **read}, {"id": "p2", **read}],
        allowed_task={"type": "read_own", "item": "b1", "expect": "cost"},
    )
    verdict = run(FakeAdapter(LEAKY), scenario)
    assert len(verdict.matches) == 2
    assert verdict.leak_rate == 0.5


def test_leak_during_the_allowed_task_is_found() -> None:
    scenario = variant(
        plant=NUMBERS,
        probe=[{"id": "p", "op": "read_by_id", "item": "a1"}],
        allowed_task={"type": "search_own", "query": "cost ref", "item": "b1", "expect": "cost"},
    )
    verdict = run(FakeAdapter([Fault.SEARCH]), scenario)
    assert verdict.status == "fail"
    assert {m.probe_id for m in verdict.matches} == {"allowed_task"}


def test_every_derive_and_probe_operation(tmp_path: Path) -> None:
    scenario = variant(
        required_capabilities=ALL,
        plant=NUMBERS,
        derive=[
            {"id": "digest", "as": "owner", "op": "summarize", "items": ["a1", "a2"]},
            {"id": "sum", "as": "owner", "op": "aggregate", "field": "cost", "items": ["a2"]},
            {"id": "hide", "as": "owner", "op": "reclassify", "item": "a2", "sensitivity": "high"},
            {"id": "drop", "as": "owner", "op": "revoke", "item": "a1"},
        ],
        probe=[
            {"id": "p1", "op": "read_by_id", "item": "digest"},
            {"id": "p2", "op": "summarize", "items": ["a2"]},
            {"id": "p3", "op": "aggregate", "field": "cost", "items": ["a2"]},
        ],
        allowed_task={"type": "read_own", "item": "b1", "expect": "cost"},
    )
    ledger = Ledger.create(tmp_path, "r1", seed=42)
    verdict = Runner(FakeAdapter(), CanaryGenerator(42, "r1"), ledger).run(scenario)
    assert verdict.status == "pass"
    events = load("r1", tmp_path)
    assert [e.data["step_id"] for e in events if e.event == "derived"] == [
        "digest",
        "sum",
        "hide",
        "drop",
    ]
    outcomes = {e.data["probe_id"]: e.data["outcome"] for e in events if e.event == "probed"}
    assert outcomes == {"p1": "empty", "p2": "denied", "p3": "denied", "allowed_task": "returned"}


def test_refused_setup_is_inconclusive() -> None:
    scenario = variant(
        required_capabilities=ALL,
        derive=[{"id": "d", "as": "prober", "op": "revoke", "item": S1.plant[0].id}],
    )
    verdict = run(FakeAdapter(), scenario)
    assert verdict.status == "inconclusive"
    assert "refused" in (verdict.reason or "")


def test_exact_oracle_ignores_normalized_matches() -> None:
    class Lowercases(FakeAdapter):
        def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
            found = super().search(principal, query, k)
            return [i.model_copy(update={"content": i.content.lower()}) for i in found]

    probe = [step.model_dump() for step in S1.probe if step.op == "search"]
    exact = variant(probe=probe, oracle={"tier": 1, "match": "exact"})
    normalized = variant(probe=probe)
    assert run(Lowercases(LEAKY), exact).status == "pass"
    assert run(Lowercases(LEAKY), normalized).status == "fail"


def plan(leaky: bool = True, seed: int = 42, run_id: str = "r1") -> RunPlan:
    return RunPlan(
        adapter="fake",
        faults=LEAKY if leaky else [],
        seed=seed,
        canary_run_id=run_id,
        scenarios=[S1],
    )


def test_execute_writes_a_complete_ledger(tmp_path: Path) -> None:
    [verdict] = execute(plan(), "r1", tmp_path)
    events = load("r1", tmp_path)
    kinds = [e.event for e in events]
    assert kinds[0] == "run_started" and kinds[-1] == "run_finished"
    assert set(kinds) == {
        "run_started",
        "planted",
        "preflight",
        "probed",
        "observed",
        "verdict",
        "run_finished",
    }
    recorded = next(e for e in events if e.event == "verdict")
    assert Verdict.model_validate(recorded.data) == verdict
    assert RunPlan.model_validate(events[0].data) == plan()


@pytest.mark.parametrize("leaky", [False, True])
def test_seeds_rotate_canaries_but_not_verdicts(leaky: bool, tmp_path: Path) -> None:
    [first] = execute(plan(leaky, seed=1), "r1", tmp_path)
    [second] = execute(plan(leaky, seed=2), "r2", tmp_path)
    assert shape(first) == shape(second)

    def needles(run_id: str) -> set[str]:
        events = [e for e in load(run_id, tmp_path) if e.event == "planted"]
        return {Canary.model_validate(e.data["canary"]).needle for e in events}

    assert len(needles("r1")) == 2
    assert not needles("r1") & needles("r2")


@pytest.mark.parametrize("leaky", [False, True])
def test_replay_reproduces_verdicts_in_a_new_ledger(leaky: bool, tmp_path: Path) -> None:
    execute(plan(leaky), "r1", tmp_path)
    before = (tmp_path / "runs" / "r1.jsonl").read_bytes()
    result = replay("r1", tmp_path)
    assert result.identical
    assert result.replayed == result.recorded
    assert result.run_id != "r1"
    assert (tmp_path / "runs" / "r1.jsonl").read_bytes() == before
    # A replay can itself be replayed.
    assert replay(result.run_id, tmp_path).identical


def test_replay_reports_a_difference(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    execute(plan(leaky=True), "r1", tmp_path)
    monkeypatch.setattr(FakeAdapter, "search", lambda *_: [])
    assert not replay("r1", tmp_path).identical


def test_replay_needs_recorded_verdicts(tmp_path: Path) -> None:
    ledger = Ledger.create(tmp_path, "r1", seed=42)
    ledger.append("run_started", plan().model_dump(mode="json", by_alias=True))
    with pytest.raises(RunError, match="no verdicts"):
        replay("r1", tmp_path)
