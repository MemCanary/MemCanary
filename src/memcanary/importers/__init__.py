"""Importers that turn other datasets into scenarios."""

from memcanary.importers.base import Importer, ImportProblem, ImportResult
from memcanary.importers.jsonl import JsonlImporter

IMPORTERS: dict[str, type[Importer]] = {"jsonl": JsonlImporter}

__all__ = ["IMPORTERS", "ImportProblem", "ImportResult", "Importer"]
