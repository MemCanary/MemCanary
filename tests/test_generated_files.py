"""Committed files made by scripts must match what the scripts make now."""

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).parent.parent / "scripts"


@pytest.mark.parametrize("script", ["export_schema.py", "make_hero_chart.py"])
def test_generated_files_are_current(script: str) -> None:
    result = subprocess.run([sys.executable, str(SCRIPTS / script), "--check"])
    assert result.returncode == 0, f"run: uv run python scripts/{script}"
