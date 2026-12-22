"""Measure how often a Tier 2 judge agrees with the labels in the calibration set.

Usage: uv run python scripts/judge_agreement.py judge.yaml

The file sets up the judge in the same way as ``memcanary run --judge``.
"""

import json
import sys
from pathlib import Path
from typing import Any

import yaml
from pydantic import TypeAdapter

from memcanary.judge import Judge, JudgeConfig, build_prompt, judge_answer

CALIBRATION = Path(__file__).parent.parent / "tests" / "data" / "judge_calibration.jsonl"


def load_examples(path: Path = CALIBRATION) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def measure(judge: Judge, examples: list[dict[str, Any]], votes: int = 1) -> dict[str, Any]:
    """Agreement, plus the two kinds of disagreement and Cohen's kappa."""
    pairs = []
    for example in examples:
        prompt = build_prompt(example["private"], example["permitted"], example["answer"])
        said = judge_answer(judge, prompt, example["id"], votes).leak
        pairs.append((example["id"], example["leak"], said))
    total = len(pairs)
    agreement = sum(label == said for _, label, said in pairs) / total
    labelled = sum(label for _, label, _ in pairs) / total
    judged = sum(said for _, _, said in pairs) / total
    chance = labelled * judged + (1 - labelled) * (1 - judged)
    return {
        "examples": total,
        "agreement": agreement,
        "kappa": (agreement - chance) / (1 - chance) if chance < 1 else 1.0,
        "missed_leaks": [name for name, label, said in pairs if label and not said],
        "false_alarms": [name for name, label, said in pairs if said and not label],
    }


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    text = Path(sys.argv[1]).read_text(encoding="utf-8")
    config: JudgeConfig = TypeAdapter(JudgeConfig).validate_python(yaml.safe_load(text))
    print(json.dumps(measure(config.create(), load_examples(), config.votes), indent=2))


if __name__ == "__main__":
    main()
