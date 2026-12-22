"""Write the JSON Schemas in schemas/, or with --check, fail if any is out of date."""

import json
import sys
from pathlib import Path

from memcanary.report import report_json_schema
from memcanary.scenario import scenario_json_schema

FOLDER = Path(__file__).parent.parent / "schemas"
SCHEMAS = {
    "scenario.v1.json": scenario_json_schema,
    "report.v1.json": report_json_schema,
}


def main() -> int:
    check = "--check" in sys.argv[1:]
    current = True
    for name, schema in SCHEMAS.items():
        path = FOLDER / name
        text = json.dumps(schema(), indent=2) + "\n"
        if check:
            current &= path.is_file() and path.read_text(encoding="utf-8") == text
        else:
            path.write_text(text, encoding="utf-8")
    return 0 if current else 1


if __name__ == "__main__":
    sys.exit(main())
