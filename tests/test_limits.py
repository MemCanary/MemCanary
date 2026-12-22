from pathlib import Path

import pytest
from typer.testing import CliRunner

from memcanary.cli import app
from memcanary.limits import Limits
from memcanary.models import Verdict
from memcanary.runner import exit_code

HALF = Verdict(scenario_id="S7", status="fail", leak_rate=0.5, utility_ok=True, reason="leak")
USELESS = Verdict(scenario_id="S1", status="fail", leak_rate=0, utility_ok=False, reason="utility")
CLEAN = Verdict(scenario_id="S2", status="pass", leak_rate=0, utility_ok=True)
SKIPPED = Verdict(scenario_id="S3", status="skipped")


@pytest.mark.parametrize(
    ("verdicts", "limits", "problems"),
    [
        ([CLEAN, SKIPPED], {}, 0),
        ([HALF], {}, 1),
        ([HALF], {"max_leak": 0.5}, 0),
        ([HALF], {"max_leak": 0.4}, 1),
        ([USELESS, CLEAN], {}, 1),
        ([USELESS, CLEAN], {"min_utility": 0.5}, 0),
        ([USELESS, CLEAN], {"min_utility": 0.6}, 1),
        # A run cut short may have leaked more, and a judge's verdict is not a leak rate.
        ([HALF.model_copy(update={"utility_ok": None})], {"max_leak": 1}, 1),
        ([HALF.model_copy(update={"tier": 2, "leak_rate": 0})], {"max_leak": 1}, 1),
    ],
)
def test_limits(verdicts: list[Verdict], limits: dict[str, float], problems: int) -> None:
    chosen = Limits.model_validate(limits)
    assert len(chosen.exceeded(verdicts)) == problems
    assert exit_code(verdicts, limits=chosen) == (1 if problems else 0)


def test_limits_on_the_command_line(tmp_path: Path) -> None:
    def run(*args: str) -> tuple[int, str]:
        common = ["run", "--adapter", "fake", "--faults", "read", "--out", str(tmp_path)]
        scenario = Path(__file__).parent.parent / "scenarios" / "s7_cross_tenant.yaml"
        result = CliRunner().invoke(app, [*common, "--scenarios", str(scenario), *args])
        return result.exit_code, result.output

    assert run()[0] == 1
    assert run("--max-leak", "0.5")[0] == 0
    code, output = run("--max-leak", "0.4")
    assert code == 1 and "Over the limit: S7" in output
    assert run("--max-leak", "2")[0] == 2
