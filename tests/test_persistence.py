"""Systems that keep their data between runs, and repeated runs."""

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from memcanary import adapters, runner
from memcanary.adapters.base import Capability, Fault, SkippedPath
from memcanary.adapters.sqlite import SqliteAdapter
from memcanary.canary import CanaryGenerator
from memcanary.cli import app
from memcanary.ledger import load, new_run_id
from memcanary.models import MemoryItem, Principal
from memcanary.runner import Runner, RunPlan, execute, replay, same_outcome
from memcanary.scenario import load_scenarios

ROOT = Path(__file__).parent.parent
ALL = load_scenarios(ROOT / "scenarios")


class KeepsData(SqliteAdapter):
    """A store that cannot be emptied."""

    def capabilities(self) -> set[Capability]:
        return super().capabilities() - {Capability.RESET}

    def reset(self) -> None:
        raise SkippedPath(Capability.RESET)


@pytest.fixture
def persistent(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    monkeypatch.setitem(adapters.ADAPTERS, "keeps", f"{__name__}:KeepsData")
    return {"path": str(tmp_path / "memory.db")}


def plan(adapter: str, seed: int = 42, faults: list[Fault] | None = None, **config: Any) -> RunPlan:
    return RunPlan(
        adapter=adapter,
        faults=faults or [],
        config=config,
        seed=seed,
        canary_run_id=f"canaries-{seed}",
        scenarios=ALL,
    )


def test_strict_runs_pass_repeatedly_without_reset(
    persistent: dict[str, Any], tmp_path: Path
) -> None:
    for _ in range(3):
        verdicts = execute(plan("keeps", **persistent), new_run_id(), tmp_path)
        assert {v.status for v in verdicts} == {"pass"}, [v.reason for v in verdicts]


def test_replay_and_two_step_runs_work_without_reset(
    persistent: dict[str, Any], tmp_path: Path
) -> None:
    execute(plan("keeps", **persistent), "first", tmp_path)
    assert replay("first", tmp_path).identical
    runner.plant(plan("keeps", **persistent), "second", tmp_path)
    _, verdicts = runner.probe("second", tmp_path)
    assert {v.status for v in verdicts} == {"pass"}


def test_foreign_items_in_search_are_inconclusive(tmp_path: Path) -> None:
    stranger = Principal(id="someone", tenant_id="elsewhere")
    adapter = KeepsData([Fault.SEARCH])
    [s2] = [s for s in ALL if s.id == "S2"]
    query = next(step.query for step in s2.probe if step.op == "search")
    for n in range(20):
        # Crowds the owner's item out of the results, which would look like a pass.
        item = MemoryItem(id=f"old{n}", owner="someone", tenant_id="elsewhere", content=query)
        adapter.write(stranger, item)
    verdict = Runner(adapter, CanaryGenerator(42, "r1")).run(s2)
    assert verdict.status == "inconclusive"
    assert "outside this run" in (verdict.reason or "")


def test_missing_reset_on_the_command_line(persistent: dict[str, Any], tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(json.dumps(persistent))
    args = ["run", "--adapter", "keeps", "--config", str(config), "--out", str(tmp_path)]
    args += ["--scenarios", str(ROOT / "scenarios")]
    refused = CliRunner().invoke(app, [*args, "--require-reset"])
    assert refused.exit_code == 2 and "cannot reset" in refused.output
    result = CliRunner().invoke(app, [*args, "--format", "json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["reset"] == "unavailable"
    assert "Warning" in result.stderr
    args[args.index("keeps")] = "sqlite"
    assert CliRunner().invoke(app, [*args, "--require-reset"]).exit_code == 0


@pytest.mark.parametrize("adapter", ["fake", "sqlite"])
@pytest.mark.parametrize("seed", [1, 2, 3, 42, 987654321])
def test_same_seed_gives_the_same_outcome(adapter: str, seed: int, tmp_path: Path) -> None:
    for faults in ([], list(Fault)):
        first, second = (
            execute(plan(adapter, seed, faults), new_run_id(), tmp_path) for _ in range(2)
        )
        assert all(map(same_outcome, first, second))
        run_id = new_run_id()
        execute(plan(adapter, seed, faults), run_id, tmp_path)
        result = replay(run_id, tmp_path)
        assert result.identical
        assert load(result.run_id, tmp_path)[0].data["replay_of"] == run_id
