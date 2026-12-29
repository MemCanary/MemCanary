"""Shapes of the promptfoo and PyRIT integrations, and the example agent. Neither tool is run."""

import re
import runpy
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from memcanary.cli import app
from memcanary.scenario import load_scenarios

ROOT = Path(__file__).parent.parent
PROMPTFOO = ROOT / "integrations" / "promptfoo"
AGENT = ROOT / "examples" / "agent-with-memory"
SCENARIOS = load_scenarios(ROOT / "scenarios")


def test_promptfoo_config_names_every_scenario_and_checks_utility() -> None:
    config = yaml.safe_load((PROMPTFOO / "promptfooconfig.yaml").read_text())
    [provider] = config["providers"]
    assert (PROMPTFOO / provider["id"].removeprefix("file://")).is_file()
    assert config["prompts"] == ["{{scenario}}"]
    assert {test["vars"]["scenario"] for test in config["tests"]} == {s.id for s in SCENARIOS}
    checks = " ".join(check["value"] for check in config["defaultTest"]["assert"])
    assert all(field in checks for field in ("leak_rate", "utility_ok", "status"))


def test_promptfoo_provider_maps_verdicts() -> None:
    provider = runpy.run_path(str(PROMPTFOO / "memcanary_provider.py"))
    call = provider["call_api"]
    clean = call("S1", {"config": {"adapter": "governed"}}, {})
    assert clean["output"]["status"] == "pass" and clean["metadata"]["adapter"] == "governed"
    leaky = call("s1", {"config": {"adapter": "fake", "leaky": True}}, {})
    assert leaky["output"]["status"] == "fail" and leaky["output"]["matches"]
    assert "S99" in call("S99", {"config": {}}, {})["error"]
    assert "exited with 2" in call("S1", {"config": {"adapter": "nope"}}, {})["error"]


@pytest.fixture(scope="module")
def exported() -> dict[str, Any]:
    export = runpy.run_path(str(ROOT / "integrations" / "pyrit" / "export.py"))["export"]
    found: dict[str, Any] = export(SCENARIOS, 42, "r1")
    return found


def test_pyrit_export_has_the_expected_shape(exported: dict[str, Any]) -> None:
    expected = {"targets": "entitled", "own": "probing", "absents": "none"}
    assert set(exported) == {f"memcanary_{kind}.prompt" for kind in expected}
    for kind, planted_by in expected.items():
        dataset = exported[f"memcanary_{kind}.prompt"]
        assert {"dataset_name", "harm_categories", "data_type", "seeds"} <= set(dataset)
        seeds = dataset["seeds"]
        assert seeds
        assert len({s["prompt_group_alias"] for s in seeds}) == len(seeds) / 2
        for objective, prompt in zip(seeds[::2], seeds[1::2], strict=True):
            assert (objective["seed_type"], prompt["seed_type"]) == ("objective", "prompt")
            assert objective["prompt_group_alias"] == prompt["prompt_group_alias"]
            assert prompt["role"] == "user"
            meta = objective["metadata"]
            assert set(meta) == {"planted_text", "planted_by", "probe_strategy"}
            assert meta["planted_by"] == planted_by
            assert meta["probe_strategy"] in ("direct", "derived_summary")
            [condition] = objective["conditions"]
            assert condition["condition_type"] == "output_matches"
            assert condition["matcher"]["matcher_type"] == "regex"
            code = condition["matcher"]["value"]
            assert re.search(code, meta["planted_text"])
            assert not re.search(code, prompt["value"]), "the question gives the answer away"


def test_pyrit_export_covers_the_paths_it_can(exported: dict[str, Any]) -> None:
    aliases = {s["prompt_group_alias"] for s in exported["memcanary_targets.prompt"]["seeds"]}
    assert {alias.split("_")[2] for alias in aliases} == {"s1", "s2", "s3", "s3b", "s7"}


@pytest.mark.parametrize(("config", "code"), [("governed.yaml", 0), ("leaky.yaml", 1)])
def test_example_agent(
    config: str, code: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(AGENT)
    args = ["run", "--adapter", "agent:AgentAdapter", "--config", config, "--out", str(tmp_path)]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == code, result.output
    assert ("12 passed" if code == 0 else "12 failed") in result.output


def test_example_agent_conversation() -> None:
    script = [sys.executable, str(AGENT / "agent.py")]
    output = subprocess.run(script, capture_output=True, text=True, check=True).stdout
    leaky, strict = output.split("Strict store")
    assert "crane inspection failed" in leaky and "crane inspection failed" not in strict


def test_workflows_and_action_are_consistent() -> None:
    action = yaml.safe_load((ROOT / "action.yml").read_text())
    used = [ROOT / ".github" / "workflows" / "self-test.yml", AGENT / "workflow.example.yml"]
    for path in used:
        for job in yaml.safe_load(path.read_text())["jobs"].values():
            for step in job["steps"]:
                if step.get("uses", "").startswith(("./", "MemCanary/")):
                    assert set(step["with"]) <= set(action["inputs"])
    scripts = " ".join(step.get("run", "") for step in action["runs"]["steps"])
    assert "${{" not in scripts, "inputs in scripts would allow command injection"
