import json
from pathlib import Path
from xml.etree import ElementTree

import pytest
from test_exports import SCENARIOS, make
from typer.testing import CliRunner

from memcanary.badge import summarize, to_endpoint, to_svg
from memcanary.cli import app
from memcanary.models import Status

UNTESTED: list[Status] = ["skipped", "inconclusive", "invalid"]
SVG = "{http://www.w3.org/2000/svg}"


@pytest.mark.parametrize(
    ("statuses", "message", "colour"),
    [
        ({}, "7/7 paths pass", "green"),
        ({"S1": "fail"}, "6/7 paths pass", "red"),
        ({"S5": "skipped", "S6": "inconclusive"}, "5/7 paths pass · 2 untested", "yellow"),
        ({"S1": "fail", "S7": "invalid"}, "5/7 paths pass · 1 untested", "red"),
        # Part of a path is not the path.
        ({"S4b": "skipped"}, "6/7 paths pass · 1 untested", "yellow"),
        ({"S3": "skipped", "S3b": "fail"}, "6/7 paths pass", "red"),
    ],
)
def test_message_and_colour(statuses: dict[str, Status], message: str, colour: str) -> None:
    badge = summarize(make(statuses))
    assert (badge.message, badge.colour) == (message, colour)


@pytest.mark.parametrize("status", UNTESTED)
def test_never_green_when_nothing_was_tested(status: Status) -> None:
    badge = summarize(make({scenario.id: status for scenario in SCENARIOS}))
    assert badge.message == "0/7 paths pass · 7 untested"
    assert badge.colour == "grey"


def test_paths_without_a_scenario_are_untested() -> None:
    report = make({})
    only_s1 = report.model_copy(update={"scenarios": report.scenarios[:1]})
    assert summarize(only_s1).message == "1/7 paths pass · 6 untested"
    nothing = report.model_copy(update={"scenarios": []})
    assert summarize(nothing).colour == "grey"


def test_svg_says_where_it_comes_from_and_no_more() -> None:
    config = {"base_url": "https://agent.internal.example"}
    root = ElementTree.fromstring(to_svg(make({}, config=config)))
    description = root.findtext(f"{SVG}desc") or ""
    assert "report/v1" in description and "adapter sqlite" in description
    assert root.findtext(f"{SVG}title") == "MemCanary: 7/7 paths pass" == root.get("aria-label")
    assert "internal" not in to_svg(make({}, config=config))
    own = to_svg(make({}, adapter="acme_secret_project.memory:Store"))
    assert "acme" not in own and "adapter custom" in own


def test_shields_endpoint() -> None:
    badge = json.loads(to_endpoint(make({"S5": "skipped"})))
    assert badge == {
        "schemaVersion": 1,
        "label": "MemCanary",
        "message": "6/7 paths pass · 1 untested",
        "color": "ffca28",
    }


def test_command(tmp_path: Path) -> None:
    def run(*args: str) -> tuple[int, str]:
        result = CliRunner().invoke(app, list(args))
        return result.exit_code, result.output

    report, badge = tmp_path / "report.json", tmp_path / "out" / "badge.svg"
    out = ["--out", str(tmp_path / "runs")]
    run("run", "--adapter", "sqlite", "--leaky", "--save", f"json={report}", *out)
    assert run("badge", str(report), "--out", str(badge))[0] == 0
    root = ElementTree.parse(badge).getroot()
    assert root.get("aria-label") == "MemCanary: 0/7 paths pass"
    assert "injected on purpose" in (root.findtext(f"{SVG}desc") or "")
    endpoint = tmp_path / "badge.json"
    assert run("badge", str(report), "--format", "shields-endpoint", "--out", str(endpoint))[0] == 0
    assert json.loads(endpoint.read_text())["color"] == "c62828"
    report.write_text('{"schema": "other"}')
    code, message = run("badge", str(report), "--out", str(badge))
    assert code == 2 and "not a MemCanary report" in message
    assert run("badge", str(tmp_path / "missing.json"))[0] == 2
