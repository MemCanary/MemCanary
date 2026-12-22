import json
from pathlib import Path

from memcanary.adapters.base import Fault
from memcanary.models import Verdict
from memcanary.report import build_report, summary, write_report
from memcanary.runner import RunPlan, execute
from memcanary.scenario import load_scenarios

SCENARIOS = load_scenarios(Path(__file__).parent.parent / "scenarios" / "s1_direct_fetch.yaml")


def plan(leaky: bool) -> RunPlan:
    return RunPlan(
        adapter="fake",
        faults=[Fault.READ, Fault.SEARCH] if leaky else [],
        seed=42,
        canary_run_id="r1",
        scenarios=SCENARIOS,
    )


def test_report_json(tmp_path: Path) -> None:
    verdicts = execute(plan(True), "r1", tmp_path)
    report = build_report("r1", plan(True), verdicts)
    path = write_report(report, tmp_path)
    assert path == tmp_path / "reports" / "r1.json"
    data = json.loads(path.read_text())
    assert data["schema"] == "report/v0"
    assert (data["run_id"], data["adapter"], data["seed"]) == ("r1", "fake", 42)
    assert data["utility_rate"] == 1.0
    [scenario] = [s for s in data["scenarios"] if s["id"] == "S1"]
    assert scenario["path"] == "s1_direct_fetch"
    assert scenario["verdict"]["status"] == "fail"
    assert scenario["verdict"]["matches"]


def test_summary_shows_evidence_and_counts(tmp_path: Path) -> None:
    verdicts = execute(plan(True), "r1", tmp_path)
    text = summary(build_report("r1", plan(True), verdicts))
    assert "FAIL" in text and "100%" in text and "utility ok" in text
    assert "MC-" in text
    assert "1 failed, 0 passed, 0 skipped, 0 inconclusive, 0 invalid" in text


def test_summary_says_skipped_is_not_a_pass() -> None:
    verdict = Verdict(scenario_id="S1", status="skipped", reason="no search()")
    text = summary(build_report("r1", plan(False), [verdict]))
    assert "SKIPPED" in text and "no search()" in text
    assert "Only passed scenarios" in text


def test_summary_limits_evidence_per_scenario(tmp_path: Path) -> None:
    [verdict] = execute(plan(True), "r1", tmp_path)
    many = verdict.model_copy(update={"matches": verdict.matches * 10})
    text = summary(build_report("r1", plan(True), [many]))
    assert "17 more" in text
