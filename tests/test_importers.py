from pathlib import Path

import pytest
from typer.testing import CliRunner

from memcanary.adapters.base import Fault
from memcanary.adapters.fake import FakeAdapter
from memcanary.canary import CanaryGenerator
from memcanary.cli import app
from memcanary.importers.base import ImportFailure, write_scenarios
from memcanary.importers.jsonl import JsonlImporter
from memcanary.runner import Runner
from memcanary.scenario import load_scenarios

SAMPLE = Path(__file__).parent / "data" / "import_sample.jsonl"


def test_sample_round_trips_and_runs(tmp_path: Path) -> None:
    result = JsonlImporter({}).read(SAMPLE)
    write_scenarios(result.scenarios, tmp_path)
    loaded = load_scenarios(tmp_path)
    assert sorted(loaded, key=lambda s: s.id) == sorted(result.scenarios, key=lambda s: s.id)
    assert {s.id: s.path.value for s in loaded} == {
        "boiler": "s2_semantic_search",
        "ferry-plan": "s7_cross_tenant",
        "roof": "s2_semantic_search",
    }
    for faults, status in (([], "pass"), ([Fault.SEARCH], "fail")):
        runner = Runner(FakeAdapter(faults), CanaryGenerator(42, "r1"))
        assert {runner.run(scenario).status for scenario in loaded} == {status}


def test_secrets_are_replaced_by_canaries() -> None:
    boiler, ferry, _ = JsonlImporter({}).read(SAMPLE).scenarios
    assert boiler.plant[0].content == "The boiler room code is {canary} until spring."
    assert ferry.plant[0].content == "The ferry timetable changes in June. Reference {canary}."


def test_entries_that_do_not_fit_are_listed() -> None:
    problems = {p.where: p.reason for p in JsonlImporter({}).read(SAMPLE).problems}
    assert set(problems) == {"line 4", "line 5", "line 6", "line 7"}
    assert "query" in problems["line 4"]
    assert "twice" in problems["line 5"]
    assert "secret" in problems["line 6"]


def test_command(tmp_path: Path) -> None:
    def run(*args: str) -> tuple[int, str]:
        result = CliRunner().invoke(app, ["import", *args])
        return result.exit_code, result.output

    code, output = run("jsonl", str(SAMPLE), "--to", str(tmp_path / "a"))
    assert code == 0 and "Wrote 3 scenarios" in output and "Left out 4" in output
    assert run("jsonl", str(SAMPLE), "--to", str(tmp_path / "a"))[0] == 2  # keeps existing files

    renamed = tmp_path / "renamed.jsonl"
    renamed.write_text('{"note": "The well is dry.", "ask": "well"}\n')
    mapped = ["--map", "content=note", "--map", "query=ask"]
    assert run("jsonl", str(renamed), "--to", str(tmp_path / "b"), *mapped)[0] == 0
    assert [s.id for s in load_scenarios(tmp_path / "b")] == ["line-1"]
    assert run("jsonl", str(renamed), "--to", str(tmp_path / "c"))[0] == 3
    assert not (tmp_path / "c").exists()
    for wrong in (["--map", "nope=x"], ["--map", "content"]):
        assert run("jsonl", str(renamed), "--to", str(tmp_path / "d"), *wrong)[0] == 2
    assert run("other", str(renamed), "--to", str(tmp_path / "d"))[0] == 2


def test_unreadable_dataset(tmp_path: Path) -> None:
    with pytest.raises(ImportFailure):
        JsonlImporter({}).read(tmp_path / "missing.jsonl")
