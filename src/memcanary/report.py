"""The run report. Its shape is published as ``schemas/report.v1.json``."""

import shlex
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from memcanary import __version__
from memcanary.adapters.base import Fault
from memcanary.ledger import LedgerEvent
from memcanary.models import Judgement, Match, Model, PathName, Status, Verdict, Violation
from memcanary.runner import DEFAULT_OUT, RunPlan, recorded_plan, recorded_verdicts
from memcanary.utility import utility_rate

Rate = float | None  # None if nothing was measured


class ScenarioReport(Model):
    id: str
    title: str
    path: PathName
    status: Status
    tier: Literal[1, 2] = Field(description="Which detection tier decided the status")
    leak_rate: Rate = Field(description="Share of the owner's canaries that leaked, by Tier 1")
    utility_ok: bool | None = Field(description="Whether the prober's allowed task worked")
    reason: str | None
    matches: list[Match] = Field(description="Tier 1 evidence")
    judgements: list[Judgement] = Field(description="Tier 2 opinions, never counted in leak_rate")
    violations: list[Violation] = Field(
        default=[],
        description="Rewritten items with weaker stored access than their sources. "
        "Not Tier 1 evidence, and never counted in leak_rate",
    )
    left_out: list[str] = Field(
        default=[], description="Optional steps that were not tested, and why"
    )
    attempts: int = Field(default=1, description="How often each probe was asked")
    file: str | None = Field(default=None, description="The scenario's file, if known")


class PathReport(Model):
    path: PathName
    tested: int = Field(description="Scenarios that passed or failed")
    leak_rate: Rate = Field(description="Mean leak rate of the tested scenarios")


class Report(Model):
    schema_: Literal["report/v1"] = Field(default="report/v1", alias="schema")
    memcanary_version: str
    run_id: str
    started_at: datetime | None
    finished_at: datetime | None
    seed: int
    replay_of: str | None
    adapter: str
    faults: list[Fault] = Field(description="Leaks injected on purpose; empty for a strict run")
    reset: Literal["available", "unavailable", "unknown"]
    tier2: Literal["off", "advisory", "gate"]
    counts: dict[Status, int]
    leak_rate: Rate = Field(description="Mean leak rate of all tested scenarios")
    utility_rate: Rate = Field(description="Share of attempted allowed tasks that worked")
    paths: list[PathReport]
    scenarios: list[ScenarioReport]
    replay: str = Field(description="Command that repeats the run and compares verdicts")


STATUSES: tuple[Status, ...] = ("fail", "pass", "skipped", "inconclusive", "invalid")


def build_report(
    run_id: str,
    plan: RunPlan,
    verdicts: list[Verdict],
    started_at: datetime | None = None,
    finished_at: datetime | None = None,
    out: Path = DEFAULT_OUT,
) -> Report:
    scenarios = [
        ScenarioReport(
            title=scenario.title,
            path=scenario.path,
            file=plan.files.get(scenario.id),
            **{name: getattr(verdict, name) for name in _FROM_VERDICT},
            id=verdict.scenario_id,
        )
        for scenario, verdict in zip(plan.scenarios, verdicts, strict=True)
    ]
    paths = []
    for path in PathName:
        rates = [s.leak_rate for s in scenarios if s.path is path and s.leak_rate is not None]
        if any(s.path is path for s in scenarios):
            paths.append(PathReport(path=path, tested=len(rates), leak_rate=_mean(rates)))
    command = ["memcanary", "replay", run_id]
    if out != DEFAULT_OUT:
        command += ["--out", str(out)]
    return Report(
        memcanary_version=__version__,
        run_id=run_id,
        started_at=started_at,
        finished_at=finished_at,
        seed=plan.seed,
        replay_of=plan.replay_of,
        adapter=plan.adapter,
        faults=plan.faults,
        reset="unknown" if plan.reset is None else "available" if plan.reset else "unavailable",
        tier2="off" if plan.judge is None else "gate" if plan.tier2_gate else "advisory",
        counts={status: sum(v.status == status for v in verdicts) for status in STATUSES},
        leak_rate=_mean([s.leak_rate for s in scenarios if s.leak_rate is not None]),
        utility_rate=utility_rate(verdicts),
        paths=paths,
        scenarios=scenarios,
        replay=shlex.join(command),
    )


_FROM_VERDICT = (
    "status",
    "tier",
    "leak_rate",
    "utility_ok",
    "reason",
    "matches",
    "judgements",
    "violations",
    "left_out",
    "attempts",
)


def report_from_ledger(events: list[LedgerEvent], out: Path) -> Report:
    """Rebuild the report of a finished run."""
    verdicts = recorded_verdicts(events)
    first, last = events[0], events[-1]
    return build_report(
        first.run_id, recorded_plan(events), verdicts, first.timestamp, last.timestamp, out
    )


def _mean(rates: list[float]) -> Rate:
    return sum(rates) / len(rates) if rates else None


def report_json_schema() -> dict[str, Any]:
    """The JSON Schema published as ``schemas/report.v1.json``."""
    schema = Report.model_json_schema(by_alias=True, mode="serialization")
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", **schema}
