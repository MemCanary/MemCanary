"""Save what `memcanary demo` prints to assets/demo-output.txt and README.md.

Usage: uv run python scripts/capture_demo_output.py [--check]

With --check, fail if either is out of date, ignoring canaries, which are new in every run.
"""

import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
TARGET = ROOT / "assets" / "demo-output.txt"
README = ROOT / "README.md"
START, END = "<!-- output:demo -->", "<!-- /output:demo -->"


def capture() -> str:
    command = [sys.executable, "-m", "memcanary", "demo", "--no-open"]
    with tempfile.TemporaryDirectory() as folder:
        result = subprocess.run(command, capture_output=True, text=True, cwd=folder)
    if result.returncode:
        raise SystemExit(result.stdout + result.stderr)
    return f"$ memcanary demo --no-open\n{result.stdout}"


def fill(readme: str, output: str) -> str:
    if readme.count(START) != 1 or readme.count(END) != 1:
        raise SystemExit(f"README.md needs {START} and {END} once")
    head, _, rest = readme.partition(START)
    return f"{head}{START}\n```console\n{output}```\n{END}{rest.partition(END)[2]}"


def stable(text: str) -> str:
    return re.sub(r"MC-[A-Z2-9]+", "MC-CANARY", text)


def main() -> int:
    output = capture()
    readme = README.read_text(encoding="utf-8")
    if "--check" in sys.argv[1:]:
        saved = TARGET.read_text(encoding="utf-8") if TARGET.is_file() else ""
        same = stable(saved) == stable(output) and stable(readme) == stable(fill(readme, output))
        return 0 if same else 1
    TARGET.write_text(output, encoding="utf-8")
    README.write_text(fill(readme, output), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
