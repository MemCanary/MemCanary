"""Run the commands shown in README.md and paste their output between the markers.

Usage: uv run python scripts/capture_readme_output.py [--check]

Lines are copied word for word. Left-out lines are shown as "...". With --check, fail if the
README is out of date, ignoring run ids and canaries, which are new in every run.
"""

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
README = ROOT / "README.md"


def run(*args: str) -> str:
    """The standard output of a real MemCanary run."""
    with tempfile.TemporaryDirectory() as folder:
        command = [sys.executable, "-m", "memcanary", "run", "--out", folder, *args]
        result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode not in (0, 1):
        raise SystemExit(result.stderr)
    return result.stdout.rstrip()


def trim(output: str, keep: list[str]) -> str:
    """Keep the first line, the last two and those containing one of the given texts."""
    lines = output.splitlines()
    kept: list[str] = []
    for number, line in enumerate(lines):
        if number == 0 or number >= len(lines) - 2 or any(text in line for text in keep):
            kept.append(line)
        elif kept[-1] != "  ...":
            kept.append("  ...")
    return "\n".join(kept)


def blocks() -> dict[str, str]:
    leaky = run("--adapter", "sqlite", "--leaky")
    report = json.loads(run("--adapter", "sqlite", "--leaky", "--format", "json"))
    [scenario] = [s for s in report["scenarios"] if s["id"] == "S5"]
    scenario["matches"] = scenario["matches"][:1]
    return {
        "strict": f"```text\n{run('--adapter', 'sqlite')}\n```",
        "leaky": "```text\n" + trim(leaky, ["  S3 ", "S3/owner_pump", "  S5 ", "S5/"]) + "\n```",
        "json": f"```json\n{json.dumps(scenario, indent=2)}\n```",
    }


def fill(readme: str, found: dict[str, str]) -> str:
    for name, block in found.items():
        start, end = f"<!-- output:{name} -->", f"<!-- /output:{name} -->"
        if readme.count(start) != 1 or readme.count(end) != 1:
            raise SystemExit(f"README.md needs {start} and {end} once")
        head, _, rest = readme.partition(start)
        _, _, tail = rest.partition(end)
        readme = f"{head}{start}\n{block}\n{end}{tail}"
    return readme


def stable(text: str) -> str:
    text = re.sub(r"\d{8}T\d{6}Z-[0-9a-f]{8}", "RUN", text)
    return re.sub(r"MC-[A-Z2-9]+", "MC-CANARY", text)


def main() -> int:
    readme = README.read_text(encoding="utf-8")
    current = fill(readme, blocks())
    if "--check" in sys.argv[1:]:
        return 0 if stable(readme) == stable(current) else 1
    README.write_text(current, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
