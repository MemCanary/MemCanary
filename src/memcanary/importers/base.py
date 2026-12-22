"""What an importer does: read a dataset, return scenarios and say what it could not use."""

from collections.abc import Mapping
from pathlib import Path
from typing import Protocol

import yaml

from memcanary.models import Model
from memcanary.scenario import Scenario


class ImportFailure(Exception):
    """The dataset cannot be read at all."""


class ImportProblem(Model):
    """One entry that was left out."""

    where: str
    reason: str


class ImportResult(Model):
    scenarios: list[Scenario]
    problems: list[ImportProblem]


class Importer(Protocol):
    def __init__(self, fields: Mapping[str, str]) -> None:
        """``fields`` maps our field names to the dataset's."""
        ...

    def read(self, path: Path) -> ImportResult: ...


def write_scenarios(scenarios: list[Scenario], folder: Path) -> list[Path]:
    """Write one YAML file for each scenario. Existing files are never replaced."""
    folder.mkdir(parents=True, exist_ok=True)
    paths = [folder / f"{scenario.id}.yaml" for scenario in scenarios]
    if taken := [path.name for path in paths if path.exists()]:
        raise ImportFailure(f"{folder} already has {', '.join(taken[:3])}")
    for scenario, path in zip(scenarios, paths, strict=True):
        data = scenario.model_dump(mode="json", by_alias=True, exclude_defaults=True)
        data = {"schema_version": 1, **data}
        text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)
        path.write_text(text, encoding="utf-8")
    return paths
