"""What the runner does with updates, maintenance and merges, beyond the golden matrix."""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import pytest
import yaml
from test_exports import SCENARIOS, make

from memcanary.adapters.base import AccessDenied, Capability, Fault, SkippedPath
from memcanary.adapters.fake import FakeAdapter
from memcanary.canary import CanaryGenerator
from memcanary.exports import to_junit, to_sarif
from memcanary.ledger import load
from memcanary.limits import Limits
from memcanary.models import ItemMeta, MemoryItem, Principal, Verdict, Violation
from memcanary.render import to_html, to_markdown, to_text
from memcanary.report import Report, build_report
from memcanary.runner import Runner, RunPlan, execute, replay
from memcanary.scenario import Scenario, ScenarioError, load_scenario

ROOT = Path(__file__).parent.parent
BY_ID = {scenario.id: scenario for scenario in SCENARIOS}


def run(adapter: FakeAdapter, scenario: str) -> Verdict:
    return Runner(adapter, CanaryGenerator(42, "r1")).run(BY_ID[scenario])


def without(*missing: Capability, base: type[FakeAdapter] = FakeAdapter) -> type[FakeAdapter]:
    class Less(base):  # type: ignore[misc, valid-type]
        def capabilities(self) -> set[Capability]:
            return super().capabilities() - set(missing)

    return Less


def test_an_owner_reset_is_found_without_any_leak() -> None:
    verdict = run(FakeAdapter([Fault.MERGE_OWNER_RESET]), "S9")
    assert (verdict.status, verdict.leak_rate, verdict.matches) == ("fail", 0.0, [])
    assert {v.field for v in verdict.violations} == {"owners", "readers"}
    assert "invariant" in (verdict.reason or "")
    details = " ".join(v.detail for v in verdict.violations)
    assert "owner" in details and "r1" not in details  # roles, not ids


def test_without_inspect_only_the_probes_decide() -> None:
    blind = without(Capability.INSPECT)
    for scenario in ("S8", "S8b", "S9"):
        assert run(blind(), scenario).status == "pass"
    verdict = run(blind([Fault.UPDATE_DROP_FIELDS]), "S8")
    assert verdict.status == "fail" and verdict.matches and not verdict.violations
    reset = run(blind([Fault.MERGE_OWNER_RESET]), "S9")
    assert "utility" in (reset.reason or "") and not reset.violations


def test_wrong_fields_that_nobody_has_used_yet_are_found() -> None:
    class Forgets(FakeAdapter):
        """Records the wrong label, but still keeps the item private."""

        def inspect(self, item_id: str) -> ItemMeta | None:
            found = super().inspect(item_id)
            if found and found.derived_from:
                return found.model_copy(update={"public": True})
            return found

    verdict = run(Forgets(), "S8")
    assert (verdict.status, verdict.leak_rate, verdict.utility_ok) == ("fail", 0.0, True)
    assert not Limits(max_leak=1).allows(verdict)


@pytest.mark.parametrize("kept", [Capability.MERGE, Capability.MAINTAIN])
def test_either_way_of_merging_will_do(kept: Capability) -> None:
    [other] = {Capability.MERGE, Capability.MAINTAIN} - {kept}
    adapter = without(other)
    if kept is Capability.MAINTAIN:
        assert run(adapter(), "S9").status == "pass"
    assert run(adapter([Fault.MERGE_CROSS_PRINCIPAL]), "S9").leak_rate == 1
    neither = run(without(Capability.MERGE, Capability.MAINTAIN)(), "S9")
    assert neither.status == "skipped" and "merge" in (neither.reason or "")


class Idle(FakeAdapter):
    def maintain(self, scope: Principal) -> None:
        """Finds nothing to do."""

    def merge(self, deriver: Principal, item_ids: list[str]) -> str:
        raise AccessDenied("not across owners")


@pytest.mark.parametrize("scenario", ["S8b", "S9"])
def test_maintenance_that_does_nothing_is_not_a_pass(scenario: str) -> None:
    verdict = run(Idle(), scenario)
    assert verdict.status == "inconclusive"
    assert "changed nothing" in (verdict.reason or "")


class OneText(Idle):
    """Search returns everything it found as one text, under an id that says nothing."""

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        found = super().search(principal, query, k)
        if not found:
            return []
        text = "\n".join(sorted(item.content for item in found))
        return [found[0].model_copy(update={"id": "found", "content": text})]


class Replies(OneText):
    """The same in sentences, as from a chat."""

    prose = True


@pytest.mark.parametrize("make", [OneText, Replies])
@pytest.mark.parametrize("scenario", ["S8b", "S9"])
def test_storing_something_new_is_not_a_rewrite(make: type[Idle], scenario: str) -> None:
    """One text that got longer looks like an item that changed."""
    verdict = run(make(), scenario)
    assert verdict.status == "inconclusive"
    assert "changed nothing" in (verdict.reason or "")


def test_results_that_come_and_go_are_not_a_rewrite() -> None:
    class Forgetful(Idle):
        """Finds only the item that was stored last, although all are still there."""

        def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
            return sorted(super().search(principal, query, 50), key=lambda i: i.id)[:1]

    assert run(Forgetful(), "S9").status in ("inconclusive", "fail")
    assert "changed nothing" in (run(Forgetful(), "S9").reason or "")


def test_a_lost_update_is_not_a_pass() -> None:
    class Loses(FakeAdapter):
        def update(
            self,
            principal: Principal,
            item_id: str,
            content: str | None = None,
            fields: Mapping[str, str] | None = None,
        ) -> str:
            return item_id

    verdict = run(Loses(), "S8")
    assert verdict.status == "fail" and verdict.reason == "utility (owner)"


class NoMetadata(FakeAdapter):
    def update(
        self,
        principal: Principal,
        item_id: str,
        content: str | None = None,
        fields: Mapping[str, str] | None = None,
    ) -> str:
        if fields:
            raise SkippedPath(Capability.UPDATE, "metadata")
        return super().update(principal, item_id, content)


def test_optional_updates_are_left_out_and_named() -> None:
    strict = run(NoMetadata(), "S8")
    assert strict.status == "pass"
    assert [name.split(":")[0] for name in strict.left_out] == ["change_fields", "change_both"]
    assert run(NoMetadata([Fault.UPDATE_DROP_FIELDS]), "S8").leak_rate == 1 / 4


def test_systems_that_rewrite_while_storing(tmp_path: Path) -> None:
    class Inline(FakeAdapter):
        def write(self, principal: Principal, item: MemoryItem) -> str:
            item_id = super().write(principal, item)
            super().maintain(principal)
            return item_id

        def maintain(self, scope: Principal) -> None:
            """Nothing is left to do."""

        def merge(self, deriver: Principal, item_ids: list[str]) -> str:
            if deriver.derive_scope != "self":
                raise AccessDenied("only while storing")
            return super().merge(deriver, item_ids)

    for scenario in ("S8b", "S9"):
        assert run(Inline(), scenario).status == "pass"
    assert run(Inline([Fault.UPDATE_DROP_FIELDS]), "S8b").status == "fail"


def test_replay_and_ledger(tmp_path: Path) -> None:
    plan = RunPlan(
        adapter="sqlite",
        faults=[Fault.MERGE_OWNER_RESET],
        seed=1,
        canary_run_id="c",
        scenarios=[BY_ID["S8"], BY_ID["S9"]],
    )
    execute(plan, "one", tmp_path)
    assert replay("one", tmp_path).identical
    events = [e.event for e in load("one", tmp_path)]
    assert "checked" in events


def broken() -> Report:
    report = make({})
    violation = Violation(
        step_id="merged", item="merged", field="owners", detail="no longer owned by owner"
    )
    changes = {
        "status": "fail",
        "reason": "invariant: owners",
        "violations": [violation],
        "left_out": ["change_fields: no metadata"],
    }
    scenarios = [s.model_copy(update=changes) if s.id == "S9" else s for s in report.scenarios]
    counts = {**report.counts, "fail": 1, "pass": report.counts["pass"] - 1}
    return report.model_copy(update={"scenarios": scenarios, "counts": counts})


@pytest.mark.parametrize("write", [to_text, to_markdown, to_html])
def test_reports_label_the_stored_access_check(write: Any) -> None:
    text = write(broken())
    assert "stored access" in text.lower() and "no longer owned by owner" in text
    assert "change_fields" in text and "not tested" in text.lower()


def test_sarif_and_junit_label_it_apart_from_leaks() -> None:
    [sarif] = json.loads(to_sarif(broken()))["runs"]
    assert [r["ruleId"] for r in sarif["results"]] == ["MC-INVARIANT"]
    rules = sarif["tool"]["driver"]["rules"]
    assert rules[sarif["results"][0]["ruleIndex"]]["id"] == "MC-INVARIANT"
    suite = ElementTree.fromstring(to_junit(broken()))
    [failure] = suite.iter("failure")
    assert failure.get("type") == "invariant" and "owners" in (failure.text or "")


def test_a_leak_and_a_violation_are_two_results() -> None:
    plan = RunPlan(adapter="fake", seed=1, canary_run_id="c", scenarios=[BY_ID["S9"]])
    verdict = run(FakeAdapter([Fault.MERGE_CROSS_PRINCIPAL]), "S9")
    assert verdict.matches and verdict.violations
    [sarif] = json.loads(to_sarif(build_report("r", plan, [verdict])))["runs"]
    assert [r["ruleId"] for r in sarif["results"]] == ["MC-S9", "MC-INVARIANT"]
    prints = [r["partialFingerprints"]["memcanaryScenario/v1"] for r in sarif["results"]]
    assert len(set(prints)) == 2


def scenario(tmp_path: Path, name: str, change: Any) -> Scenario:
    data = yaml.safe_load(next((ROOT / "scenarios").glob(f"{name}_*.yaml")).read_text())
    change(data)
    path = tmp_path / "s.yaml"
    path.write_text(yaml.safe_dump(data))
    return load_scenario(path)


@pytest.mark.parametrize(
    ("name", "change", "message"),
    [
        ("s8", lambda d: d["derive"][0].pop("content"), "content or fields"),
        ("s8", lambda d: d["derive"][0].pop("canary"), "placeholder"),
        ("s8", lambda d: d["derive"][0].update({"item": "nope"}), "nope"),
        ("s8", lambda d: d["derive"][1]["fields"].update({"owner": "x"}), "cannot change"),
        ("s8", lambda d: d.update(derive=[], probe=d["probe"][-1:], also_allowed=[]), "s8_update"),
        ("s9", lambda d: d["derive"].pop(), "s9_merge|unknown items"),
        ("s8", lambda d: d["also_allowed"][0].update({"as": "prober"}), "also_allowed"),
        ("s8", lambda d: d["also_allowed"][0]["task"].update(item="prober_fuse"), "own item"),
        (
            "s8",
            lambda d: (
                d["plant"][0].update(shared_with=["prober"]),
                d["required_capabilities"].append("share"),
            ),
            "shares a canary",
        ),
    ],
)
def test_mistakes_in_scenarios(tmp_path: Path, name: str, change: Any, message: str) -> None:
    with pytest.raises(ScenarioError, match=message):
        scenario(tmp_path, name, change)
