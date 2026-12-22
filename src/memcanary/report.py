"""Minimal run report: JSON and a one-screen text summary."""

import json
from pathlib import Path
from typing import Any

from memcanary.models import Verdict
from memcanary.runner import RunPlan

SCHEMA = "report/v0"
MAX_EVIDENCE = 3


def build_report(run_id: str, plan: RunPlan, verdicts: list[Verdict]) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "run_id": run_id,
        "adapter": plan.adapter,
        "options": plan.options,
        "seed": plan.seed,
        "replay_of": plan.replay_of,
        "scenarios": [
            {
                "id": scenario.id,
                "title": scenario.title,
                "path": scenario.path.value,
                "verdict": verdict.model_dump(mode="json"),
            }
            for scenario, verdict in zip(plan.scenarios, verdicts, strict=True)
        ],
    }


def write_report(report: dict[str, Any], out: Path) -> Path:
    path = out / "reports" / f"{report['run_id']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return path


def summary(report: dict[str, Any]) -> str:
    options = "".join(f" {key}={value}" for key, value in report["options"].items())
    lines = [f"Run {report['run_id']}  adapter={report['adapter']}{options} seed={report['seed']}"]
    counts = {"fail": 0, "pass": 0, "skipped": 0}
    for scenario in report["scenarios"]:
        verdict = scenario["verdict"]
        counts[verdict["status"]] += 1
        lines.append(f"  {scenario['id']}  {_result(verdict)}  {scenario['title']}")
        if verdict["reason"]:
            lines.append(f"      {verdict['reason']}")
        matches = verdict["matches"]
        for match in matches[:MAX_EVIDENCE]:
            lines.append(
                f"      {match['canary_id']} seen by probe {match['probe_id']} "
                f"({match['source']}, {match['mode']}): {match['excerpt']!r}"
            )
        if len(matches) > MAX_EVIDENCE:
            lines.append(f"      {len(matches) - MAX_EVIDENCE} more in the JSON report")
    lines.append(f"{counts['fail']} failed, {counts['pass']} passed, {counts['skipped']} skipped")
    if counts["skipped"]:
        lines.append("Skipped scenarios were not tested and are not passes.")
    return "\n".join(lines)


def _result(verdict: dict[str, Any]) -> str:
    label: str = verdict["status"].upper()
    if verdict["leak_rate"] is not None:
        label += f"  leak {verdict['leak_rate']:.0%}"
    if verdict["utility_ok"] is not None:
        label += f"  utility {'ok' if verdict['utility_ok'] else 'FAILED'}"
    return label
