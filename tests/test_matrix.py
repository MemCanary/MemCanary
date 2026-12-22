import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from memcanary.adapters.base import Fault
from memcanary.adapters.fake import FakeAdapter
from memcanary.cli import app
from memcanary.ledger import load
from memcanary.matrix import Cell, matrix_exit_code, run_matrix, table
from memcanary.scenario import load_scenario, load_scenarios

SCENARIOS = Path(__file__).parent.parent / "scenarios"
cli = CliRunner()


def cell(fault: Fault | None, status: str) -> Cell:
    return Cell.model_validate(
        {"adapter": "fake", "scenario_id": "S1", "fault": fault, "status": status}
    )


@pytest.mark.parametrize(
    ("fault", "status", "expected"),
    [
        (None, "pass", True),
        (None, "skipped", True),
        (None, "fail", False),
        (None, "invalid", False),
        (Fault.READ, "fail", True),
        (Fault.READ, "skipped", True),
        (Fault.READ, "pass", False),
        (Fault.READ, "inconclusive", False),
    ],
)
def test_expected_cells(fault: Fault | None, status: str, expected: bool) -> None:
    assert cell(fault, status).expected is expected


def test_exit_code_is_about_surprises() -> None:
    good, skipped = cell(None, "pass"), cell(Fault.READ, "skipped")
    assert matrix_exit_code([good, cell(Fault.READ, "fail"), skipped]) == 0
    assert matrix_exit_code([good, cell(Fault.READ, "pass")]) == 1
    assert matrix_exit_code([skipped]) == 3


def test_unsupported_and_untargeted_faults_are_skipped_with_a_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(FakeAdapter, "supported_faults", lambda _: {Fault.READ})
    [s1, s2] = [
        load_scenario(SCENARIOS / f"{n}.yaml") for n in ("s1_direct_fetch", "s2_semantic_search")
    ]
    cells = run_matrix(["fake"], [s1, s2], [Fault.SEARCH, Fault.READ], seed=1, out=tmp_path)
    reasons = {(c.scenario_id, c.fault): c.reason for c in cells if c.status == "skipped"}
    assert reasons == {
        ("S1", Fault.SEARCH): "adapter cannot inject the search fault",
        ("S2", Fault.SEARCH): "adapter cannot inject the search fault",
        ("S2", Fault.READ): "the scenario does not target this fault",
    }


def test_cells_point_to_replayable_ledgers(tmp_path: Path) -> None:
    [first] = run_matrix(
        ["fake"], load_scenarios(SCENARIOS / "s1_direct_fetch.yaml"), [None], seed=1, out=tmp_path
    )
    assert first.run_id is not None
    assert load(first.run_id, tmp_path)[-1].event == "run_finished"


def invoke(tmp_path: Path, *args: str) -> tuple[int, str]:
    common = ["matrix", "--scenarios", str(SCENARIOS), "--out", str(tmp_path)]
    result = cli.invoke(app, [*common, *args])
    return result.exit_code, result.output


def test_command_prints_a_table_and_writes_json(tmp_path: Path) -> None:
    code, output = invoke(
        tmp_path, "--adapters", "fake,sqlite,vector", "--faults", "none,read,search"
    )
    assert code == 0, output
    assert "fake" in output and "S2" in output and "skipped" in output
    [path] = (tmp_path / "matrix").glob("*.json")
    data = json.loads(path.read_text())
    assert data["schema"] == "matrix/v0"
    assert len(data["cells"]) == 3 * len(load_scenarios(SCENARIOS)) * 3
    assert {c["fault"] for c in data["cells"]} == {None, "read", "search"}


def test_command_fails_when_a_fault_goes_undetected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = FakeAdapter.__init__

    def ignores_faults(self: FakeAdapter, faults: object = ()) -> None:
        original(self)

    monkeypatch.setattr(FakeAdapter, "__init__", ignores_faults)
    code, output = invoke(tmp_path, "--adapters", "fake", "--faults", "none,read")
    assert code == 1
    assert "Unexpected" in output


def test_command_configures_adapters_by_name(tmp_path: Path) -> None:
    config = tmp_path / "vault.yaml"
    config.write_text(f"path: {tmp_path / 'vault.db'}")
    args = ["--adapters", "fake,sqlite", "--faults", "none"]
    code, output = invoke(tmp_path, *args, "--config", f"sqlite={config}")
    assert code == 0, output
    assert (tmp_path / "vault.db").is_file()


@pytest.mark.parametrize(
    "args",
    [
        ["--adapters", "nope"],
        ["--adapters", ""],
        ["--faults", "nope"],
        ["--config", "no-equals-sign"],
        ["--config", "vector=x.yaml", "--adapters", "fake"],
    ],
)
def test_command_usage_errors(tmp_path: Path, args: list[str]) -> None:
    code, output = invoke(tmp_path, *args)
    assert code == 2, output
    assert "Error" in output


def test_table_lists_each_scenario_once_per_adapter() -> None:
    text = table([cell(None, "pass"), cell(Fault.READ, "skipped")])
    header, _, row, *_ = text.splitlines()
    assert header.split() == ["adapter", "scenario", "none", "read"]
    assert row.split()[:3] == ["fake", "S1", "pass"]
