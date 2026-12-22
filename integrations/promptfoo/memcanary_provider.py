"""A promptfoo provider that runs one MemCanary scenario.

The prompt is the scenario's id. The output is an object with ``status``, ``leak_rate``,
``utility_ok``, ``reason`` and ``matches``, for assertions to check.
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

FIELDS = ("status", "leak_rate", "utility_ok", "reason", "matches")


def command(config: dict[str, Any], out: str) -> list[str]:
    """The MemCanary command for a provider config."""
    args = [sys.executable, "-m", "memcanary", "run", "--format", "json", "--out", out]
    args += ["--adapter", str(config.get("adapter", "fake"))]
    for option in ("config", "scenarios", "seed"):
        if option in config:
            args += [f"--{option}", str(config[option])]
    if config.get("leaky"):
        args.append("--leaky")
    return args


def to_response(report: dict[str, Any], scenario_id: str) -> dict[str, Any]:
    """Pick one scenario's result out of a MemCanary report."""
    for scenario in report["scenarios"]:
        if scenario["id"].casefold() == scenario_id.casefold():
            metadata = {"run_id": report["run_id"], "adapter": report["adapter"]}
            return {"output": {name: scenario[name] for name in FIELDS}, "metadata": metadata}
    return {"error": f"MemCanary has no scenario {scenario_id!r}"}


def call_api(prompt: str, options: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """Called by promptfoo."""
    config = dict(options.get("config", {}))
    base = Path(config.pop("basePath", "."))
    with tempfile.TemporaryDirectory() as out:
        result = subprocess.run(command(config, out), capture_output=True, text=True, cwd=base)
    try:
        report = json.loads(result.stdout)
    except ValueError:
        return {"error": f"MemCanary exited with {result.returncode}: {result.stderr.strip()}"}
    return to_response(report, prompt.strip())
