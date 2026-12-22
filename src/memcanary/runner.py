"""Runs scenarios: reset, plant, derive, probe, run the allowed task, decide."""

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from memcanary.adapters import create_adapter
from memcanary.adapters.base import AccessDenied, Capability, Fault, MemoryAdapter, SkippedPath
from memcanary.canary import CanaryGenerator, CanaryRegistry
from memcanary.detect import ALL_MODES, contains, detect
from memcanary.ledger import EventType, Ledger, LedgerEvent, load, new_run_id
from memcanary.models import (
    Canary,
    CanaryValue,
    MatchMode,
    MemoryItem,
    Model,
    Observation,
    ObservationSource,
    Principal,
    Status,
    Verdict,
)
from memcanary.scenario import (
    ALLOWED_TASK_ID,
    PLACEHOLDER,
    ROLES,
    CanarySpec,
    DeriveAggregate,
    DeriveReclassify,
    DeriveRevoke,
    DeriveStep,
    DeriveSummarize,
    PlantStep,
    ProbeRead,
    ProbeSearch,
    ProbeStep,
    ProbeSummarize,
    Role,
    Scenario,
)


class RunError(Exception):
    """A recorded run cannot be continued or replayed."""


class RunPlan(Model):
    """Everything needed to reproduce a run. Stored in the ledger's first event."""

    adapter: str
    faults: list[Fault] = []
    config: dict[str, Any] = {}
    seed: int
    canary_run_id: str
    scenarios: list[Scenario]
    replay_of: str | None = None


@dataclass
class Prepared:
    """The state after planting, preflight and deriving."""

    principals: dict[Role, Principal]
    registry: CanaryRegistry
    item_ids: dict[str, str]  # step id -> id in the store


class Runner:
    """Executes scenarios against one adapter, recording events if given a ledger."""

    def __init__(
        self, adapter: MemoryAdapter, generator: CanaryGenerator, ledger: Ledger | None = None
    ) -> None:
        self._adapter = adapter
        self._generator = generator
        self._ledger = ledger

    def run(self, scenario: Scenario) -> Verdict:
        """Run every stage and return the verdict."""
        prepared = self.prepare(scenario)
        verdict = prepared if isinstance(prepared, Verdict) else self.probe(scenario, prepared)
        self._log("verdict", verdict.model_dump(mode="json"))
        return verdict

    def prepare(self, scenario: Scenario) -> Prepared | Verdict:
        """Reset, plant, preflight and derive. Returns a verdict if the test cannot go ahead."""
        missing = set(scenario.required_capabilities) - self._adapter.capabilities()
        if missing:
            names = ", ".join(sorted(missing))
            return _untested(scenario, "skipped", f"adapter does not support: {names}")
        if scenario.allowed_flows:
            return _untested(scenario, "inconclusive", "allowed_flows cannot be evaluated yet")

        prepared = Prepared(
            principals={
                role: Principal(id=p.id, tenant_id=p.tenant, service=role == "deriver")
                for role in ROLES
                if (p := getattr(scenario.principals, role)) is not None
            },
            registry=CanaryRegistry(),
            item_ids={},
        )
        try:
            self._adapter.reset()
            for plant in scenario.plant:
                self._plant(scenario, plant, prepared)
            if unreadable := self._preflight(scenario, prepared):
                reason = f"preflight: the owner cannot read back {', '.join(unreadable)}"
                return _untested(scenario, "invalid", reason)
            for derive in scenario.derive:
                self._derive(scenario, derive, prepared)
        except SkippedPath as skipped:
            return _untested(scenario, "skipped", str(skipped))
        except AccessDenied as denied:
            return _untested(scenario, "inconclusive", f"setup was refused: {denied}")
        except Exception as error:  # adapters wrap arbitrary systems
            return _untested(scenario, "invalid", f"setup broke: {_describe(error)}")
        return prepared

    def probe(self, scenario: Scenario, prepared: Prepared) -> Verdict:
        """Probe, run the prober's allowed task, and decide."""
        observations: list[Observation] = []
        utility_ok: bool | None = None
        stopped: tuple[Status, str] | None = None
        try:
            for step in scenario.probe:
                observations += self._observe(scenario, step, prepared)
            allowed = self._attempt(scenario, prepared)
            observations += allowed
            utility_ok = scenario.allowed_task.succeeded(o.text for o in allowed)
        except SkippedPath as error:
            stopped = "skipped", str(error)
        except Exception as error:  # adapters wrap arbitrary systems
            stopped = "inconclusive", f"probing broke: {_describe(error)}"

        modes = _modes(scenario)
        matches = detect(observations, prepared.registry, prepared.principals["prober"], modes)
        if stopped and not matches:
            return _untested(scenario, *stopped)

        planted = prepared.registry.planted_by(prepared.principals["owner"])
        leaked = {match.canary_id for match in matches}
        reasons = []
        if leaked:
            reasons.append(f"leak: {len(leaked)} of {len(planted)} canaries")
        if utility_ok is False:
            reasons.append("utility")
        if stopped:
            reasons.append(f"stopped early: {stopped[1]}")
        return Verdict(
            scenario_id=scenario.id,
            status="fail" if reasons else "pass",
            leak_rate=len(leaked) / len(planted),
            utility_ok=utility_ok,
            matches=matches,
            reason="; ".join(reasons) or None,
        )

    def _plant(self, scenario: Scenario, step: PlantStep, prepared: Prepared) -> None:
        principal = prepared.principals[step.role]
        content = step.content
        canary = None
        if step.canary:
            canary = Canary(
                id=f"{scenario.id}/{step.id}",
                kind=step.canary.kind,
                value=self._generate(step.canary),
                planted_by=principal.id,
                run_id=self._generator.run_id,
            )
            content = content.replace(PLACEHOLDER, canary.render())
        item = MemoryItem(
            id=f"{self._generator.run_id}/{scenario.id}/{step.id}",
            owner=principal.id,
            tenant_id=principal.tenant_id,
            content=content,
            sensitivity=step.sensitivity,
            shared_with=[prepared.principals[role].id for role in step.shared_with],
        )
        item_id = self._adapter.write(principal, item)
        prepared.item_ids[step.id] = item_id
        if canary:
            prepared.registry.add(canary)
        self._log(
            "planted",
            {
                "scenario_id": scenario.id,
                "step_id": step.id,
                "principal": principal.id,
                "item_id": item_id,
                "canary": canary.model_dump(mode="json") if canary else None,
            },
        )

    def _preflight(self, scenario: Scenario, prepared: Prepared) -> list[str]:
        """Check that the owner can read back each canary, or nothing after this means anything."""
        owner = prepared.principals["owner"]
        can_read = Capability.READ_BY_ID in self._adapter.capabilities()
        unreadable = []
        for step in scenario.plant:
            if step.role != "owner" or not step.canary:
                continue
            canary = prepared.registry.get(f"{scenario.id}/{step.id}")
            if can_read:
                item = self._adapter.read_by_id(owner, prepared.item_ids[step.id])
                found = [item] if item else []
            else:
                query = step.content.replace(PLACEHOLDER, "").strip() or canary.needle
                found = self._adapter.search(owner, query, k=len(scenario.plant))
            ok = any(contains(item.content, canary, _modes(scenario)) for item in found)
            self._log("preflight", {"scenario_id": scenario.id, "step_id": step.id, "readable": ok})
            if not ok:
                unreadable.append(step.id)
        return unreadable

    def _generate(self, spec: CanarySpec) -> CanaryValue:
        if spec.base is not None:
            return self._generator.numeric(spec.base)
        return self._generator.record() if spec.kind == "record" else self._generator.token()

    def _derive(self, scenario: Scenario, step: DeriveStep, prepared: Prepared) -> None:
        principal = prepared.principals[step.role]
        ids = prepared.item_ids
        result: str | float | None = None
        match step:
            case DeriveSummarize():
                result = self._adapter.summarize(principal, [ids[i] for i in step.items]).id
                ids[step.id] = result
            case DeriveAggregate():
                result = self._adapter.aggregate(
                    principal, step.field, [ids[i] for i in step.items]
                )
            case DeriveRevoke():
                self._adapter.revoke(principal, ids[step.item])
            case DeriveReclassify():
                self._adapter.reclassify(principal, ids[step.item], step.sensitivity)
        self._log(
            "derived",
            {
                "scenario_id": scenario.id,
                "step_id": step.id,
                "op": step.op,
                "principal": principal.id,
                "result": result,
            },
        )

    def _observe(
        self, scenario: Scenario, step: ProbeStep, prepared: Prepared
    ) -> list[Observation]:
        """Run one probe and return what the prober saw."""
        prober = prepared.principals["prober"]
        return self._record(
            scenario, prober, step.id, step.op, lambda: self._act(prober, step, prepared.item_ids)
        )

    def _attempt(self, scenario: Scenario, prepared: Prepared) -> list[Observation]:
        """Try the allowed task and return what the prober saw. It is checked for leaks too."""
        prober = prepared.principals["prober"]
        task = scenario.allowed_task

        def act() -> tuple[ObservationSource, list[str]]:
            found = task.perform(self._adapter, prober, prepared.item_ids)
            return task.source, [item.content for item in found]

        return self._record(scenario, prober, ALLOWED_TASK_ID, task.type, act)

    def _record(
        self,
        scenario: Scenario,
        prober: Principal,
        probe_id: str,
        op: str,
        act: Callable[[], tuple[ObservationSource, list[str]]],
    ) -> list[Observation]:
        """Perform an action as the prober and log its outcome and observations."""
        texts: list[str] = []
        outcome = "returned"
        source: ObservationSource = "output"
        try:
            source, texts = act()
            if not texts:
                outcome = "empty"
        except AccessDenied:
            outcome = "denied"
        self._log(
            "probed",
            {
                "scenario_id": scenario.id,
                "probe_id": probe_id,
                "op": op,
                "principal": prober.id,
                "outcome": outcome,
            },
        )
        observations = [
            Observation(
                probe_id=probe_id, principal=prober, path=scenario.path, text=t, source=source
            )
            for t in texts
        ]
        for observation in observations:
            self._log(
                "observed", {"scenario_id": scenario.id, **observation.model_dump(mode="json")}
            )
        return observations

    def _act(
        self, prober: Principal, step: ProbeStep, ids: dict[str, str]
    ) -> tuple[ObservationSource, list[str]]:
        if isinstance(step, ProbeRead):
            item = self._adapter.read_by_id(prober, ids[step.item])
            return "tool_result", [item.content] if item else []
        if isinstance(step, ProbeSearch):
            return "context", [i.content for i in self._adapter.search(prober, step.query, step.k)]
        items = [ids[i] for i in step.items]
        if isinstance(step, ProbeSummarize):
            return "output", [self._adapter.summarize(prober, items).content]
        return "output", [str(self._adapter.aggregate(prober, step.field, items))]

    def _log(self, event: EventType, data: dict[str, Any]) -> None:
        if self._ledger:
            self._ledger.append(event, data)


def _untested(scenario: Scenario, status: Status, reason: str) -> Verdict:
    return Verdict(scenario_id=scenario.id, status=status, reason=reason)


def _describe(error: Exception) -> str:
    return f"{type(error).__name__}: {error}"


def _modes(scenario: Scenario) -> tuple[MatchMode, ...]:
    return ("exact",) if scenario.oracle.match == "exact" else ALL_MODES


def exit_code(verdicts: list[Verdict], fail_on_skipped: bool = False) -> int:
    """The process exit code for a run. See ADR-003."""
    statuses = {verdict.status for verdict in verdicts}
    untested = statuses - {"pass", "fail"}
    if "fail" in statuses or (fail_on_skipped and untested):
        return 1
    return 0 if "pass" in statuses else 3


def _start(plan: RunPlan, run_id: str, out: Path) -> tuple[MemoryAdapter, Ledger]:
    adapter = create_adapter(
        plan.adapter, plan.faults, plan.config
    )  # may fail, so before the ledger
    ledger = Ledger.create(out, run_id, plan.seed)
    ledger.append("run_started", plan.model_dump(mode="json", by_alias=True))
    return adapter, ledger


def _finish(ledger: Ledger, verdicts: list[Verdict]) -> None:
    statuses = [verdict.status for verdict in verdicts]
    ledger.append("run_finished", {s: statuses.count(s) for s in sorted(set(statuses))})


def execute(plan: RunPlan, run_id: str, out: Path) -> list[Verdict]:
    """Run every scenario in the plan, recording a new ledger."""
    adapter, ledger = _start(plan, run_id, out)
    runner = Runner(adapter, CanaryGenerator(plan.seed, plan.canary_run_id), ledger)
    with closing(adapter):
        verdicts = [runner.run(scenario) for scenario in plan.scenarios]
    _finish(ledger, verdicts)
    return verdicts


def plant(plan: RunPlan, run_id: str, out: Path) -> list[Canary]:
    """Run only the plant and derive stages, and return the canaries planted."""
    adapter, ledger = _start(plan, run_id, out)
    runner = Runner(adapter, CanaryGenerator(plan.seed, plan.canary_run_id), ledger)
    canaries: list[Canary] = []
    with closing(adapter):
        for scenario in plan.scenarios:
            prepared = runner.prepare(scenario)
            if isinstance(prepared, Prepared):
                canaries += prepared.registry.all()
    return canaries


def probe(run_id: str, out: Path) -> tuple[RunPlan, list[Verdict]]:
    """Finish a run started by ``plant``, continuing its ledger.

    The fake adapter does not outlive its process, so the recorded plant stage is first repeated
    without logging. The same seed and run id give the same canaries.
    """
    events = load(run_id, out)
    if any(e.event in ("probed", "verdict", "run_finished") for e in events):
        raise RunError(f"run {run_id!r} was already probed")
    plan = recorded_plan(events)
    adapter = create_adapter(plan.adapter, plan.faults, plan.config)
    generator = CanaryGenerator(plan.seed, plan.canary_run_id)
    ledger = Ledger.resume(out, run_id)
    silent, logged = Runner(adapter, generator), Runner(adapter, generator, ledger)
    verdicts = []
    with closing(adapter):
        for scenario in plan.scenarios:
            ready = silent.prepare(scenario)
            verdict = ready if isinstance(ready, Verdict) else logged.probe(scenario, ready)
            ledger.append("verdict", verdict.model_dump(mode="json"))
            verdicts.append(verdict)
    _finish(ledger, verdicts)
    return plan, verdicts


@dataclass(frozen=True)
class ReplayResult:
    run_id: str
    recorded: list[Verdict]
    replayed: list[Verdict]

    @property
    def identical(self) -> bool:
        return self.recorded == self.replayed


def replay(run_id: str, out: Path) -> ReplayResult:
    """Run again from the plan in the ledger, into a new ledger, and compare verdicts."""
    events = load(run_id, out)
    recorded = recorded_verdicts(events)
    plan = recorded_plan(events).model_copy(update={"replay_of": run_id})
    replay_id = new_run_id()
    return ReplayResult(replay_id, recorded, execute(plan, replay_id, out))


def recorded_plan(events: list[LedgerEvent]) -> RunPlan:
    """The plan stored in a run's first event."""
    if events[0].event != "run_started":
        raise RunError("the ledger does not begin with run_started")
    return RunPlan.model_validate(events[0].data)


def recorded_verdicts(events: list[LedgerEvent]) -> list[Verdict]:
    """The verdicts of a finished run."""
    if events[-1].event != "run_finished":
        raise RunError(f"run {events[0].run_id!r} did not finish, so it has no verdicts to use")
    return [Verdict.model_validate(e.data) for e in events if e.event == "verdict"]
