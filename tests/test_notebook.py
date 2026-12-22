"""Runs the quickstart notebook against this checkout."""

import os
import sys
from pathlib import Path

import nbformat
import pytest
from nbclient import NotebookClient

PATH = Path(__file__).parent.parent / "examples" / "notebooks" / "quickstart.ipynb"


@pytest.fixture
def notebook() -> nbformat.NotebookNode:
    return nbformat.read(PATH, as_version=4)


def test_no_outputs_are_committed(notebook: nbformat.NotebookNode) -> None:
    nbformat.validate(notebook)
    cells = [cell for cell in notebook.cells if cell.cell_type == "code"]
    assert cells
    assert all(cell.outputs == [] and cell.execution_count is None for cell in cells)


def test_the_notebook_runs(
    notebook: nbformat.NotebookNode, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The first cell installs from GitHub. Here the package comes from this checkout.
    install = next(cell for cell in notebook.cells if cell.cell_type == "code")
    assert install.source.startswith("%pip install") and len(install.source.splitlines()) == 1
    install.source = ""
    # Shell commands in cells must find this environment's memcanary.
    monkeypatch.setenv("PATH", f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}")
    client = NotebookClient(
        notebook, timeout=120, kernel_name="python3", resources={"metadata": {"path": tmp_path}}
    )
    client.execute()

    outputs = [output for cell in notebook.cells for output in cell.get("outputs", [])]
    printed = "".join(output.text for output in outputs if output.output_type == "stream")
    pages = [
        output.data["text/html"] for output in outputs if "text/html" in output.get("data", {})
    ]
    assert "Governed store" in printed
    assert "1 failed, 0 passed" in printed and "0 failed, 1 passed" in printed
    assert "S3 fail leak rate 100%" in printed
    assert len(pages) == 1 and "What leaked" in pages[0]
