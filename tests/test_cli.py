import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from memcanary import __version__
from memcanary.adapters import create_adapter
from memcanary.adapters.base import Fault
from memcanary.adapters.fake import FakeAdapter
from memcanary.cli import app

SCENARIOS = Path(__file__).parent.parent / "scenarios"
cli = CliRunner()


def invoke(out: Path, *args: str) -> tuple[int, str]:
    result = cli.invoke(app, [*args, "--out", str(out)])
    return result.exit_code, result.output


def run_ids(out: Path) -> list[str]:
    return sorted(path.stem for path in (out / "runs").glob("*.jsonl"))


def test_version() -> None:
    result = cli.invoke(app, ["version"])
    assert result.exit_code == 0
    assert result.output.strip() == __version__ == "0.1.0a1"


@pytest.mark.parametrize(
    ("flags", "code", "word"),
    [(["--leaky"], 1, "FAIL"), (["--faults", "read"], 1, "FAIL"), ([], 0, "PASS")],
)
def test_run_replay_and_report(tmp_path: Path, flags: list[str], code: int, word: str) -> None:
    common = ["--adapter", "fake", "--scenarios", str(SCENARIOS), "--seed", "42"]
    exit_code, output = invoke(tmp_path, "run", *common, *flags)
    assert exit_code == code
    assert word in output
    [run_id] = run_ids(tmp_path)
    assert (tmp_path / "reports" / f"{run_id}.json").is_file()

    exit_code, output = invoke(tmp_path, "replay", run_id)
    assert exit_code == 0
    assert "identical" in output

    exit_code, output = invoke(tmp_path, "report", run_id)
    assert exit_code == 0 and word in output
    exit_code, output = invoke(tmp_path, "report", run_id, "--format", "json")
    assert json.loads(output)["run_id"] == run_id


def test_plant_then_probe_continues_the_same_run(tmp_path: Path) -> None:
    exit_code, output = invoke(tmp_path, "plant", "--leaky", "--scenarios", str(SCENARIOS))
    assert exit_code == 0
    assert "MC-" in output
    [run_id] = run_ids(tmp_path)

    assert invoke(tmp_path, "report", run_id)[0] == 2  # no verdicts yet
    exit_code, output = invoke(tmp_path, "probe", run_id)
    assert exit_code == 1 and "FAIL" in output
    assert run_ids(tmp_path) == [run_id]
    assert invoke(tmp_path, "replay", run_id)[0] == 0

    exit_code, output = invoke(tmp_path, "probe", run_id)
    assert exit_code == 2 and "already" in output


def test_replay_that_differs_exits_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    invoke(tmp_path, "run", "--leaky", "--scenarios", str(SCENARIOS))
    [run_id] = run_ids(tmp_path)
    monkeypatch.setattr(FakeAdapter, "search", lambda *_: [])
    exit_code, output = invoke(tmp_path, "replay", run_id)
    assert exit_code == 1
    assert "DIFFERENT" in output


@pytest.mark.parametrize("adapter", ["fake", "sqlite", "vector"])
def test_leaky_injects_every_supported_fault(tmp_path: Path, adapter: str) -> None:
    run = ["run", "--adapter", adapter, "--leaky", "--scenarios", str(SCENARIOS)]
    exit_code, output = invoke(tmp_path, *run)
    supported = create_adapter(adapter).supported_faults()
    assert exit_code == 1
    assert output.splitlines()[0] == (
        f"Adapter {adapter}, faults: {', '.join(f for f in Fault if f in supported)}"
    )


def test_leaky_needs_an_adapter_with_faults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(FakeAdapter, "supported_faults", lambda _: set())
    exit_code, output = invoke(tmp_path, "run", "--leaky", "--scenarios", str(SCENARIOS))
    assert exit_code == 2 and "cannot inject" in output


def test_nothing_tested_exits_3_and_bad_flags_exit_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = ["run", "--scenarios", str(SCENARIOS)]
    monkeypatch.setattr(FakeAdapter, "capabilities", lambda _: set())
    assert invoke(tmp_path, *run)[0] == 3  # all skipped
    assert invoke(tmp_path, *run, "--fail-on-skipped")[0] == 1
    monkeypatch.undo()
    monkeypatch.setattr(FakeAdapter, "read_by_id", lambda *_: None)
    exit_code, output = invoke(tmp_path, *run)
    assert exit_code == 3 and "INVALID" in output
    assert invoke(tmp_path, *run, "--no-such-flag")[0] == 2


def test_config_file_reaches_the_adapter_and_replay(tmp_path: Path) -> None:
    config = tmp_path / "vault.yaml"
    config.write_text(f"path: {tmp_path / 'vault.db'}")
    run = ["run", "--adapter", "sqlite", "--scenarios", str(SCENARIOS)]
    assert invoke(tmp_path, *run, "--config", str(config))[0] == 0
    assert (tmp_path / "vault.db").is_file()
    [run_id] = run_ids(tmp_path)
    assert invoke(tmp_path, "replay", run_id)[0] == 0

    for text in ("- a list", "a: ["):
        config.write_text(text)
        exit_code, output = invoke(tmp_path, *run, "--config", str(config))
        assert exit_code == 2 and "config" in output


def test_usage_errors_exit_2(tmp_path: Path) -> None:
    scenarios = ["--scenarios", str(SCENARIOS)]
    for args in (
        ["run", "--adapter", "nope", *scenarios],
        ["run", "--faults", "read,nope", *scenarios],
        ["run", "--scenarios", str(tmp_path / "missing")],
        ["replay", "nope"],
        ["report", "../nope"],
    ):
        exit_code, output = invoke(tmp_path, *args)
        assert exit_code == 2, output
        assert "Error" in output
    assert not (tmp_path / "runs").exists()
