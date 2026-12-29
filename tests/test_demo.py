from pathlib import Path

import pytest
from typer.testing import CliRunner

from memcanary import cli
from memcanary.demo import can_open_browser, run_demo


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    pages: list[str] = []
    monkeypatch.setattr(cli.webbrowser, "open", pages.append)
    return pages


def demo(*args: str) -> tuple[int, str]:
    result = CliRunner().invoke(cli.app, ["demo", *args])
    return result.exit_code, result.output


def test_shows_both_stores(tmp_path: Path, opened: list[str]) -> None:
    code, output = demo("--no-open", "--out", str(tmp_path))
    assert code == 0
    assert output.count("FAIL  leak 100%") == output.count("PASS  leak 0%") == 12
    assert "S3/owner_pump" in output and "MC-" in output
    page = (tmp_path / "demo.html").read_text()
    reports = sorted((tmp_path / "reports").glob("*.html"))
    assert len(reports) == 2
    assert all(f'href="reports/{report.name}"' in page for report in reports)
    assert opened == []


def test_opens_the_page_only_for_a_person(
    tmp_path: Path, opened: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "can_open_browser", lambda: False)
    demo("--out", str(tmp_path))
    assert opened == []
    monkeypatch.setattr(cli, "can_open_browser", lambda: True)
    demo("--out", str(tmp_path))
    assert opened == [(tmp_path / "demo.html").resolve().as_uri()]


def test_can_open_browser() -> None:
    assert can_open_browser({}, "darwin")
    assert can_open_browser({"DISPLAY": ":0"}, "linux")
    assert not can_open_browser({}, "linux")
    assert not can_open_browser({"CI": "true"}, "darwin")


def test_a_surprise_exits_1(
    tmp_path: Path, opened: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    good = run_demo(42, tmp_path)
    good.governed = good.baseline
    monkeypatch.setattr(cli, "run_demo", lambda seed, out: good)
    assert demo("--no-open", "--out", str(tmp_path))[0] == 1
