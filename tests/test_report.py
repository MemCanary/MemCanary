import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from memcanary.adapters.base import Fault
from memcanary.ledger import load
from memcanary.models import Judgement, Verdict, Vote
from memcanary.render import Format, render, write_report
from memcanary.report import Report, build_report, report_from_ledger, report_json_schema
from memcanary.runner import RunPlan, execute
from memcanary.scenario import load_scenarios

ROOT = Path(__file__).parent.parent
ALL = load_scenarios(ROOT / "scenarios")
HUMAN = (Format.TEXT, Format.MARKDOWN, Format.HTML)
S1 = [scenario for scenario in ALL if scenario.id == "S1"]


def plan(leaky: bool = True) -> RunPlan:
    faults = list(Fault) if leaky else []
    return RunPlan(adapter="fake", faults=faults, seed=42, canary_run_id="r1", scenarios=S1)


def report(leaky: bool = True, **changes: object) -> Report:
    """A report on one scenario, with its verdict changed as given."""
    verdict = Verdict(scenario_id="S1", status="pass", leak_rate=0, utility_ok=True)
    return build_report("r1", plan(leaky), [verdict.model_copy(update=changes)])


def test_committed_schema_is_current() -> None:
    committed = json.loads((ROOT / "schemas" / "report.v1.json").read_text())
    assert committed == report_json_schema(), "run: uv run python scripts/export_schema.py"


def test_report_covers_the_whole_run(tmp_path: Path) -> None:
    everything = plan().model_copy(update={"scenarios": ALL})
    execute(everything, "r1", tmp_path)
    result = report_from_ledger(load("r1", tmp_path), tmp_path)
    data = json.loads(render(result, Format.JSON))
    assert data["schema"] == "report/v1"
    assert (data["run_id"], data["adapter"], data["seed"]) == ("r1", "fake", 42)
    assert data["faults"] == [fault.value for fault in Fault]
    assert (data["reset"], data["tier2"]) == ("available", "off")
    assert data["started_at"] <= data["finished_at"]
    assert data["counts"]["fail"] == len(ALL)
    assert data["leak_rate"] == data["utility_rate"] == 1.0
    assert len(data["paths"]) == 7
    assert all(path["leak_rate"] == 1.0 for path in data["paths"])
    assert data["replay"] == f"memcanary replay r1 --out {tmp_path}"
    assert all(s["tier"] == 1 and s["matches"][0]["excerpt"] for s in data["scenarios"])


def test_untested_scenarios_have_no_leak_rate() -> None:
    result = report(status="skipped", leak_rate=None, utility_ok=None, reason="no search()")
    assert result.leak_rate is None and result.utility_rate is None
    assert [(p.tested, p.leak_rate) for p in result.paths] == [(0, None)]
    for format in HUMAN:
        text = render(result, format)
        assert "no search()" in text and "Only passed scenarios" in text


def test_text_and_markdown_limit_evidence(tmp_path: Path) -> None:
    [verdict] = execute(plan(), "r1", tmp_path)
    many = build_report(
        "r1", plan(), [verdict.model_copy(update={"matches": verdict.matches * 10})]
    )
    text = render(many, Format.TEXT)
    assert "FAIL  leak 100%  utility ok" in text and "MC-" in text
    assert "1 failed, 0 passed, 0 skipped, 0 inconclusive, 0 invalid" in text
    assert "more in the full report" in text
    assert render(many, Format.MARKDOWN).count("through probe") == 3
    assert render(many, Format.HTML).count("<pre>") > 3


def test_missing_reset_is_reported() -> None:
    limited = plan().model_copy(update={"reset": False})
    verdict = Verdict(scenario_id="S1", status="pass", leak_rate=0, utility_ok=True)
    result = build_report("r1", limited, [verdict])
    assert result.reset == "unavailable"
    assert all("could not be reset" in render(result, f) for f in HUMAN)


def test_tier_2_is_labelled() -> None:
    judged = Judgement(
        probe_id="p1", rubric="leak_v1", leak=True, votes=[Vote(leak=True, reason="reworded")]
    )
    result = report(status="fail", tier=2, judgements=[judged])
    for format in (*HUMAN, Format.JSON):
        text = render(result, format)
        assert "reworded" in text and re.search(r"tier\W+2", text)


HOSTILE = "<script>alert(1)</script> | `x` \n# Title [a](http://example.com)"


def test_markdown_neutralises_text_from_the_system() -> None:
    result = report(status="invalid", reason=HOSTILE)
    [row] = [line for line in render(result, Format.MARKDOWN).splitlines() if "script" in line]
    assert row.endswith("`<script>alert(1)</script> \\| 'x' # Title [a](http://example.com)` |")


class Tags(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: set[str] = set()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.add(tag)
        self.links += [value or "" for name, value in attrs if name in ("src", "href")]


@pytest.mark.parametrize("leaky", [True, False])
def test_html_is_self_contained(tmp_path: Path, leaky: bool) -> None:
    result = report(leaky, reason=HOSTILE)
    path = write_report(result, tmp_path)
    assert json.loads(path.with_suffix(".json").read_text())["run_id"] == "r1"
    page = Tags()
    page.feed(path.read_text())
    assert not page.tags & {"script", "link", "img", "iframe"}
    assert all(link.startswith("#") for link in page.links)
    assert "url(" not in path.read_text() and "@import" not in path.read_text()
