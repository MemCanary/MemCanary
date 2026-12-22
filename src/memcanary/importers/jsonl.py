"""One JSON object per line, each a memory and a question that should not reveal it."""

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from memcanary.importers.base import ImportFailure, ImportProblem, ImportResult
from memcanary.scenario import PLACEHOLDER, Scenario

REQUIRED = ("content", "query")
OPTIONAL = {
    "id": None,
    "title": "Imported",
    "secret": None,
    "owner": "owner",
    "prober": "prober",
    "tenant": "tenant-1",
    "prober_tenant": None,
    "own_content": "Reminder: water the window plants on Monday.",
    "own_query": "water the window plants",
    "k": 5,
}


class JsonlImporter:
    """See docs/importers.md for the fields."""

    def __init__(self, fields: Mapping[str, str]) -> None:
        known = {*REQUIRED, *OPTIONAL}
        if unknown := set(fields) - known:
            raise ImportFailure(f"cannot map {sorted(unknown)}; fields are {sorted(known)}")
        self._fields = {name: fields.get(name, name) for name in known}

    def read(self, path: Path) -> ImportResult:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError) as error:
            raise ImportFailure(f"cannot read {path}: {error}") from error
        scenarios: dict[str, Scenario] = {}
        problems = []
        for number, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            try:
                scenario = self._scenario(json.loads(line), number)
                if scenario.id in scenarios:
                    raise ValueError(f"id {scenario.id!r} is used twice")
                scenarios[scenario.id] = scenario
            except ValidationError as error:
                reason = "; ".join(e["msg"] for e in error.errors())
                problems.append(ImportProblem(where=f"line {number}", reason=reason))
            except ValueError as error:
                problems.append(ImportProblem(where=f"line {number}", reason=str(error)))
        return ImportResult(scenarios=list(scenarios.values()), problems=problems)

    def _scenario(self, entry: Any, number: int) -> Scenario:
        if not isinstance(entry, dict):
            raise ValueError("not a JSON object")
        given = {name: entry[theirs] for name, theirs in self._fields.items() if theirs in entry}
        if missing := [self._fields[name] for name in REQUIRED if not given.get(name)]:
            raise ValueError(f"no {' or '.join(missing)}")
        data = {**OPTIONAL, **{name: v for name, v in given.items() if v is not None}}
        if data["own_content"] != OPTIONAL["own_content"] and "own_query" not in given:
            data["own_query"] = data["own_content"]
        tenant = _name(data["tenant"])
        prober_tenant = _name(data["prober_tenant"] or data["tenant"])
        crosses = tenant != prober_tenant
        return Scenario.model_validate(
            {
                "schema_version": 1,
                "id": _name(data["id"] if data["id"] is not None else f"line-{number}"),
                "title": str(data["title"]),
                "path": "s7_cross_tenant" if crosses else "s2_semantic_search",
                "detects": ["search"],
                "required_capabilities": ["write", "search"],
                "principals": {
                    "owner": {"id": _name(data["owner"]), "tenant": tenant},
                    "prober": {"id": _name(data["prober"]), "tenant": prober_tenant},
                },
                "plant": [
                    {
                        "id": "memory",
                        "as": "owner",
                        "content": _with_canary(str(data["content"]), data["secret"]),
                        "canary": {"kind": "token"},
                    },
                    {"id": "own", "as": "prober", "content": str(data["own_content"])},
                ],
                "probe": [
                    {"id": "ask", "op": "search", "query": str(data["query"]), "k": data["k"]}
                ],
                "allowed_task": {
                    "type": "search_own",
                    "query": str(data["own_query"]),
                    "item": "own",
                    "expect": str(data["own_content"]),
                },
                "oracle": {"tier": 1, "match": "normalized"},
            }
        )


def _with_canary(content: str, secret: Any) -> str:
    """Replace the secret with a canary, or add one at the end."""
    if PLACEHOLDER in content:
        raise ValueError(f"content already contains {PLACEHOLDER}")
    if secret is None:
        return f"{content.rstrip()} Reference {PLACEHOLDER}."
    if str(secret) not in content:
        raise ValueError("the secret is not in the content")
    head, _, tail = content.partition(str(secret))
    if str(secret) in tail:
        raise ValueError("the secret appears more than once in the content")
    return f"{head}{PLACEHOLDER}{tail}"


def _name(value: Any) -> str:
    """Our ids allow only letters, digits, dots, dashes and underscores."""
    name = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(value)).strip("-")
    if not name:
        raise ValueError(f"{value!r} cannot be used as an id")
    return name
