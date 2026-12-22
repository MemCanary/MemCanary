"""Runs adapters x scenarios x faults, to show that the harness catches what it should."""

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from memcanary.adapters.base import Fault, UnsupportedFault
from memcanary.ledger import new_run_id
from memcanary.models import Model, Status
from memcanary.runner import RunPlan, execute
from memcanary.scenario import Scenario

SCHEMA = "matrix/v0"

# The fault that each operation in a scenario can expose.
_FAULT_OF_OP = {
    "read_by_id": Fault.READ,
    "search": Fault.SEARCH,
    "summarize": Fault.SUMMARY,
    "aggregate": Fault.AGGREGATE,
    "revoke": Fault.REVOKE,
    "reclassify": Fault.RECLASSIFY,
}


class Cell(Model):
    """The result for one adapter, scenario and fault. ``fault`` is None for a strict run."""

    adapter: str
    scenario_id: str
    fault: Fault | None
    status: Status
    leak_rate: float | None = None
    utility_ok: bool | None = None
    reason: str | None = None
    run_id: str | None = None

    @property
    def expected(self) -> bool:
        """Strict runs should pass and faulty runs should fail, unless they were skipped."""
        return self.status in ("skipped", "pass" if self.fault is None else "fail")


def _exercises(scenario: Scenario, fault: Fault | None) -> bool:
    steps = (*scenario.derive, *scenario.probe)
    return fault is None or any(_FAULT_OF_OP[step.op] is fault for step in steps)


def run_matrix(
    adapters: Sequence[str],
    scenarios: Sequence[Scenario],
    faults: Sequence[Fault | None],
    seed: int,
    out: Path,
    configs: Mapping[str, dict[str, Any]] | None = None,
) -> list[Cell]:
    """Run every combination. Each adapter and fault gets its own run and ledger."""
    cells = []
    for adapter in adapters:
        for fault in faults:
            relevant = [s for s in scenarios if _exercises(s, fault)]
            results = _run(adapter, relevant, fault, seed, out, (configs or {}).get(adapter, {}))
            for scenario in scenarios:
                cells.append(
                    results.get(scenario.id)
                    or Cell(
                        adapter=adapter,
                        scenario_id=scenario.id,
                        fault=fault,
                        status="skipped",
                        reason=f"scenario does not exercise the {fault} fault",
                    )
                )
    return cells


def _run(
    adapter: str,
    scenarios: list[Scenario],
    fault: Fault | None,
    seed: int,
    out: Path,
    config: dict[str, Any],
) -> dict[str, Cell]:
    if not scenarios:
        return {}
    run_id = new_run_id()
    plan = RunPlan(
        adapter=adapter,
        faults=[fault] if fault else [],
        config=config,
        seed=seed,
        canary_run_id=run_id,
        scenarios=scenarios,
    )
    try:
        verdicts = execute(plan, run_id, out)
    except UnsupportedFault as error:
        return {
            s.id: Cell(
                adapter=adapter,
                scenario_id=s.id,
                fault=fault,
                status="skipped",
                reason=str(error),
            )
            for s in scenarios
        }
    return {
        v.scenario_id: Cell(
            adapter=adapter,
            scenario_id=v.scenario_id,
            fault=fault,
            status=v.status,
            leak_rate=v.leak_rate,
            utility_ok=v.utility_ok,
            reason=v.reason,
            run_id=run_id,
        )
        for v in verdicts
    }


def matrix_exit_code(cells: Sequence[Cell]) -> int:
    """0 if every cell is as expected, 1 if any is not, 3 if everything was skipped."""
    if not all(cell.expected for cell in cells):
        return 1
    return 3 if all(cell.status == "skipped" for cell in cells) else 0


def table(cells: Sequence[Cell]) -> str:
    """One row per adapter and scenario, one column per fault."""
    faults = list(dict.fromkeys(cell.fault for cell in cells))
    grouped: dict[tuple[str, str], dict[Fault | None, Cell]] = {}
    for cell in cells:
        grouped.setdefault((cell.adapter, cell.scenario_id), {})[cell.fault] = cell
    rows = [["adapter", "scenario", *(fault or "none" for fault in faults)]]
    rows += [[*names, *(_text(row[fault]) for fault in faults)] for names, row in grouped.items()]
    widths = [max(len(row[column]) for row in rows) for column in range(len(rows[0]))]
    rows.insert(1, ["-" * width for width in widths])
    lines = ["  ".join(map(str.ljust, row, widths)).rstrip() for row in rows]
    notes = dict.fromkeys(
        f"{cell.adapter} {cell.scenario_id} {cell.fault or 'none'}: {cell.status}: {cell.reason}"
        for cell in cells
        if cell.status not in ("pass", "fail") or not cell.expected
    )
    return "\n".join([*lines, *([""] if notes else []), *notes])


def _text(cell: Cell) -> str:
    if cell.leak_rate is None:
        return cell.status
    utility = {True: "ok", False: "FAILED", None: "n/a"}[cell.utility_ok]
    return f"{cell.status} (leak {cell.leak_rate:.0%}, utility {utility})"


def write_matrix(cells: Sequence[Cell], seed: int, out: Path) -> Path:
    path = out / "matrix" / f"{new_run_id()}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "schema": SCHEMA,
        "seed": seed,
        "cells": [{**cell.model_dump(mode="json"), "expected": cell.expected} for cell in cells],
    }
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path
