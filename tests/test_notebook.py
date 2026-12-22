"""Runs the quickstart notebook against this checkout.

A notebook kernel would be another dependency, so the notebook syntax that the cells use
is handled here. ``%pip`` is skipped, because the package is already installed.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).parent.parent
NOTEBOOK = json.loads((ROOT / "examples/notebooks/quickstart.ipynb").read_text(encoding="utf-8"))
CELLS = [cell for cell in NOTEBOOK["cells"] if cell["cell_type"] == "code"]


def test_no_outputs_are_committed() -> None:
    assert CELLS
    assert all(cell["outputs"] == [] and cell["execution_count"] is None for cell in CELLS)


def test_every_cell_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pages: list[str] = []
    monkeypatch.setitem(sys.modules, "IPython", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "IPython.display", SimpleNamespace(HTML=pages.append))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}")
    commands: list[tuple[str, int]] = []
    names: dict[str, Any] = {}

    def shell(command: str) -> None:
        done = subprocess.run(
            command.format(**names), shell=True, capture_output=True, text=True, encoding="utf-8"
        )
        commands.append((command, done.returncode))
        print(done.stdout, done.stderr)

    names["shell"] = shell
    for cell in CELLS:
        lines = []
        for line in "".join(cell["source"]).splitlines():
            if line.startswith("%"):
                assert line.startswith("%pip install")
            else:
                lines.append(f"shell({line[1:]!r})" if line.startswith("!") else line)
        exec("\n".join(lines), names)

    # A leak is exit code 1.
    assert [code for _, code in commands] == ["--leaky" in command for command, _ in commands]
    assert len(commands) == 3
    assert "What leaked" in pages[0]
    assert "S3 fail leak rate 100%" in capsys.readouterr().out
