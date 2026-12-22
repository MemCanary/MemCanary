"""Write schemas/scenario.v1.json, or with --check, fail if it is out of date."""

import json
import sys
from pathlib import Path

from memcanary.scenario import scenario_json_schema

TARGET = Path(__file__).parent.parent / "schemas" / "scenario.v1.json"


def main() -> int:
    text = json.dumps(scenario_json_schema(), indent=2) + "\n"
    if "--check" in sys.argv[1:]:
        return 0 if TARGET.read_text(encoding="utf-8") == text else 1
    TARGET.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
