import json
import shutil
import subprocess
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import pytest
from typer.testing import CliRunner

from memcanary.canary import TOKEN
from memcanary.cli import app
from memcanary.exports import to_junit, to_sarif
from memcanary.models import Match, Status, Verdict
from memcanary.report import Report, build_report
from memcanary.runner import RunPlan
from memcanary.scenario import bundled_scenarios, load_scenarios, scenario_files

DATA = Path(__file__).parent / "data"
SCENARIOS = load_scenarios(bundled_scenarios())


def make(statuses: dict[str, Status], why: str = "because", **plan: Any) -> Report:
    """A report with these statuses. The other scenarios pass."""
    verdicts = []
    for scenario in SCENARIOS:
        status = statuses.get(scenario.id, "pass")
        tested = status in ("pass", "fail")
        leak = Match(
            canary_id=f"{scenario.id}/owner_item",
            probe_id="search",
            source="context",
            mode="exact",
            excerpt="private words MC-ABCDEFGH \x00 <&>",
        )
        verdicts.append(
            Verdict(
                scenario_id=scenario.id,
                status=status,
                leak_rate=(status == "fail") if tested else None,
                utility_ok=True if tested else None,
                matches=[leak] if status == "fail" else [],
                reason=None if status == "pass" else f"{why} \x01 {status} <&>",
            )
        )
    settings = {"adapter": "sqlite", "seed": 1, "canary_run_id": "r", "scenarios": SCENARIOS}
    files = scenario_files(bundled_scenarios())
    return build_report("run-1", RunPlan(**{**settings, "files": files, **plan}), verdicts)


MIXED: dict[str, Status] = {
    "S1": "fail",
    "S3b": "fail",
    "S5": "skipped",
    "S6": "inconclusive",
    "S7": "invalid",
}


def test_sarif() -> None:
    [run] = json.loads(to_sarif(make(MIXED)))["runs"]
    rules = run["tool"]["driver"]["rules"]
    assert [rule["id"] for rule in rules] == [*(f"MC-S{n}" for n in range(1, 10)), "MC-INVARIANT"]
    first, second = run["results"]
    assert (first["ruleId"], second["ruleId"]) == ("MC-S1", "MC-S3")
    assert rules[second["ruleIndex"]]["id"] == "MC-S3"
    assert "S1/owner_item through search" in first["message"]["text"]
    place = first["locations"][0]["physicalLocation"]
    assert place["artifactLocation"]["uri"] == "scenarios/s1_direct_fetch.yaml"
    notes = run["invocations"][0]["toolExecutionNotifications"]
    assert [note["descriptor"]["id"] for note in notes] == ["skipped", "inconclusive", "invalid"]


def test_alerts_stay_the_same_between_runs() -> None:
    def prints(report: Report) -> list[dict[str, str]]:
        return [
            r["partialFingerprints"] for r in json.loads(to_sarif(report))["runs"][0]["results"]
        ]

    one = prints(make(MIXED))
    assert one == prints(make(MIXED, seed=9)) != prints(make(MIXED, adapter="vector"))
    assert one[0] != one[1]


@pytest.mark.parametrize(
    "why",
    [
        "setup broke: RuntimeError: private words",
        "leak: 1 of 1; stopped early: probing broke: ValueError: private words",
        "setup was refused: private words",
        "tier 2: ValueError: private words",
    ],
)
def test_neither_format_quotes_the_tested_system(why: str) -> None:
    report = make(MIXED, why)
    for text in (to_sarif(report), to_junit(report)):
        assert not TOKEN.search(text) and "private words" not in text


@pytest.mark.parametrize("statuses", [{}, MIXED])
def test_sarif_fits_the_official_schema(statuses: dict[str, Status]) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads((DATA / "sarif-schema-2.1.0.json").read_text())
    validator = jsonschema.Draft4Validator(schema)
    assert not list(validator.iter_errors(json.loads(to_sarif(make(statuses)))))
    assert list(validator.iter_errors({"version": "2.1.0"}))  # it does find mistakes


def test_junit() -> None:
    suite = ElementTree.fromstring(to_junit(make(MIXED)))
    assert suite.attrib | {"name": "", "time": ""} == {
        "name": "",
        "tests": "12",
        "failures": "2",
        "errors": "0",
        "skipped": "3",
        "time": "",
    }
    cases = {case.attrib["name"].split()[0]: case for case in suite}
    assert "S1/owner_item" in (cases["S1"].findtext("failure") or "")
    assert cases["S5"].find("skipped") is not None
    assert len(cases["S2"].findall("failure") + cases["S2"].findall("skipped")) == 0
    values = {p.attrib["name"]: p.attrib["value"] for p in cases["S1"].iter("property")}
    assert values == {"leak_rate": "1.0", "utility_ok": "true"}


@pytest.mark.skipif(not shutil.which("xmllint"), reason="needs xmllint")
@pytest.mark.parametrize("statuses", [{}, MIXED])
def test_junit_fits_the_schema(statuses: dict[str, Status], tmp_path: Path) -> None:
    file = tmp_path / "junit.xml"
    file.write_text(to_junit(make(statuses)))
    command = ["xmllint", "--noout", "--schema", str(DATA / "junit.xsd"), str(file)]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_save_writes_copies(tmp_path: Path) -> None:
    def run(*args: str) -> int:
        command = ["run", "--adapter", "sqlite", "--leaky", "--out", str(tmp_path), *args]
        return CliRunner().invoke(app, command).exit_code

    sarif, junit = tmp_path / "a" / "x.sarif", tmp_path / "x.xml"
    assert run("--save", f"sarif={sarif}", "--save", f"junit={junit}") == 1
    assert len(json.loads(sarif.read_text())["runs"][0]["results"]) == 15
    assert junit.read_text().count("<failure") == 12
    assert run("--save", "pdf=x") == run("--save", "sarif") == 2


def test_files_are_named_without_private_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = (bundled_scenarios() / "s1_direct_fetch.yaml").read_text()
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine" / "one.yaml").write_text(text)
    assert scenario_files(tmp_path / "mine") == {"S1": "one.yaml"}
    monkeypatch.chdir(tmp_path)
    assert scenario_files(Path("mine")) == {"S1": "mine/one.yaml"}
