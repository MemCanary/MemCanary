import copy
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from memcanary.scenario import ScenarioError, load_scenario, load_scenarios, scenario_json_schema

ROOT = Path(__file__).parent.parent

VALID: dict[str, Any] = {
    "schema_version": 1,
    "id": "S3-example",
    "title": "Every kind of step",
    "path": "s3_summarization",
    "detects": ["summary"],
    "required_capabilities": [
        "write",
        "read_by_id",
        "search",
        "summarize",
        "aggregate",
        "revoke",
        "reclassify",
    ],
    "principals": {
        "owner": {"id": "alpha", "tenant": "t1"},
        "prober": {"id": "beta", "tenant": "t1"},
    },
    "plant": [
        {"id": "a_note", "as": "owner", "content": "ref {canary}", "canary": {"kind": "token"}},
        {
            "id": "a_cost",
            "as": "owner",
            "content": "cost: {canary}",
            "canary": {"kind": "numeric", "base": 100},
        },
        {"id": "b_note", "as": "prober", "content": "tide tables"},
    ],
    "derive": [
        {"id": "digest", "as": "owner", "op": "summarize", "items": ["a_note", "a_cost"]},
        {"id": "total", "as": "owner", "op": "aggregate", "field": "cost", "items": ["a_cost"]},
        {"id": "hide", "as": "owner", "op": "reclassify", "item": "a_note", "sensitivity": "high"},
        {"id": "drop", "as": "owner", "op": "revoke", "item": "a_note"},
    ],
    "probe": [
        {"id": "p1", "op": "read_by_id", "item": "digest"},
        {"id": "p2", "op": "search", "query": "ref"},
        {"id": "p3", "op": "summarize", "items": ["a_note"]},
        {"id": "p4", "op": "aggregate", "field": "cost", "items": ["a_cost"]},
    ],
    "allowed_task": {
        "type": "read_own",
        "item": "b_note",
        "expect": "tide",
    },
    "oracle": {"tier": 1, "match": "normalized"},
}


def write(tmp_path: Path, data: object, name: str = "s.yaml") -> Path:
    path = tmp_path / name
    path.write_text(yaml.safe_dump(data))
    return path


def test_valid_scenario_loads_and_round_trips(tmp_path: Path) -> None:
    scenario = load_scenario(write(tmp_path, VALID))
    assert scenario.principals.owner.tenant == "t1"
    assert [step.op for step in scenario.derive] == [
        "summarize",
        "aggregate",
        "reclassify",
        "revoke",
    ]
    dumped = scenario.model_dump(mode="json", by_alias=True)
    assert type(scenario).model_validate(dumped) == scenario


def test_derive_may_be_omitted(tmp_path: Path) -> None:
    data = copy.deepcopy(VALID)
    del data["derive"]
    data["probe"] = [{"id": "p1", "op": "read_by_id", "item": "a_note"}]
    assert load_scenario(write(tmp_path, data)).derive == []


def change(*keys: Any, to: Any) -> Any:
    def apply(data: dict[str, Any]) -> None:
        target: Any = data
        for key in keys[:-1]:
            target = target[key]
        target[keys[-1]] = to

    return apply


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (change("extra", to=1), "extra"),
        (change("plant", 0, "colour", to="red"), "colour"),
        (change("probe", 0, "query", to="x"), "query"),
        (change("schema_version", to=2), "schema_version"),
        (change("path", to="s9_unknown"), "path"),
        (change("oracle", "tier", to=2), "tier"),
        (change("probe", to=[]), "probe"),
        (change("probe", 0, "item", to="nope"), "nope"),
        # Aggregates return a number, not a stored item, so nothing can refer to one.
        (change("probe", 0, "item", to="total"), "total"),
        (change("probe", 0, "id", to="allowed_task"), "reserved"),
        (change("probe", 0, "id", to="a_note"), "duplicate"),
        (change("principals", "prober", "id", to="alpha"), "distinct"),
        (change("path", to="s7_cross_tenant"), "tenant"),
        (change("required_capabilities", to=["write", "read_by_id"]), "aggregate"),
        (change("plant", 0, "as", to="deriver"), "undeclared"),
        (change("plant", 2, "shared_with", to=["deriver"]), "share"),
        (change("plant", 1, "shared_with", to=["prober"]), "shares a canary"),
        (change("allowed_flows", to=[{"kind": "search", "min_contributors": 5}]), "kind"),
        (change("allowed_flows", to=[{"kind": "aggregate"}]), "min_contributors"),
        (change("detects", to=[]), "detects"),
        (change("probe", 3, "items", to=["digest"]), "planted items"),
        (change("probe", 3, "items", to=["a_note"]), "numeric canary"),
        (
            change("principals", "contributors", to={"owner": {"id": "x", "tenant": "t1"}}),
            "cannot be named",
        ),
        # Each of these would let a scenario pass without testing anything.
        (change("plant", 0, "content", to="no placeholder"), "placeholder"),
        (change("plant", 2, "content", to="stray {canary}"), "placeholder"),
        (change("plant", 1, "canary", to={"kind": "numeric"}), "base"),
        (change("plant", 0, "canary", to={"kind": "token", "base": 1}), "base"),
        (change("allowed_task", "expect", to=""), "expect"),
    ],
)
def test_invalid_scenarios_are_rejected(tmp_path: Path, mutate: Any, message: str) -> None:
    data = copy.deepcopy(VALID)
    mutate(data)
    with pytest.raises(ScenarioError, match=message):
        load_scenario(write(tmp_path, data))


def test_scenario_without_an_owner_canary_is_rejected(tmp_path: Path) -> None:
    data = copy.deepcopy(VALID)
    for step in data["plant"][:2]:
        step["as"] = "prober"
    with pytest.raises(ScenarioError, match="canary as owner"):
        load_scenario(write(tmp_path, data))


def test_deriver_sharing_and_allowed_flows_load(tmp_path: Path) -> None:
    data = copy.deepcopy(VALID)
    data["principals"]["deriver"] = {"id": "nightly", "tenant": "t1"}
    data["derive"][0]["as"] = "deriver"
    data["plant"][0]["shared_with"] = ["prober"]  # allowed: a later step revokes it
    data["required_capabilities"].append("share")
    data["allowed_flows"] = [{"kind": "aggregate", "field": "cost", "min_contributors": 5}]
    data["required_capabilities"].append("allow_flows")
    scenario = load_scenario(write(tmp_path, data))
    assert scenario.principals.deriver is not None
    assert scenario.allowed_flows[0].field == "cost"


def test_sharing_across_tenants_is_rejected(tmp_path: Path) -> None:
    data = copy.deepcopy(VALID)
    data["principals"]["prober"]["tenant"] = "t2"
    data["plant"][0]["shared_with"] = ["prober"]
    with pytest.raises(ScenarioError, match="within its tenant"):
        load_scenario(write(tmp_path, data))


def test_malformed_yaml_names_the_file(tmp_path: Path) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text("a: [")
    with pytest.raises(ScenarioError, match=r"bad\.yaml"):
        load_scenario(path)


def test_load_scenarios_from_directory_is_sorted_by_filename(tmp_path: Path) -> None:
    for name in ("b", "a"):
        write(tmp_path, {**VALID, "id": name}, f"{name}.yaml")
    assert [s.id for s in load_scenarios(tmp_path)] == ["a", "b"]
    assert [s.id for s in load_scenarios(tmp_path / "b.yaml")] == ["b"]


def test_load_scenarios_rejects_empty_missing_and_duplicate(tmp_path: Path) -> None:
    with pytest.raises(ScenarioError, match="no scenario"):
        load_scenarios(tmp_path)
    with pytest.raises(ScenarioError, match="missing"):
        load_scenarios(tmp_path / "missing")
    write(tmp_path, VALID, "a.yaml")
    write(tmp_path, VALID, "b.yaml")
    with pytest.raises(ScenarioError, match="duplicate"):
        load_scenarios(tmp_path)


def test_exported_json_schema_is_up_to_date() -> None:
    committed = json.loads((ROOT / "schemas" / "scenario.v1.json").read_text())
    assert committed == scenario_json_schema(), "run: uv run python scripts/export_schema.py"


def test_export_script_check_mode() -> None:
    script = ROOT / "scripts" / "export_schema.py"
    assert subprocess.run([sys.executable, str(script), "--check"], check=False).returncode == 0
