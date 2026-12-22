"""Runs scenarios: reset, plant, derive, probe, run the allowed task, decide."""

import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from memcanary.adapters import create_adapter
from memcanary.adapters.base import AccessDenied, Capability, Fault, MemoryAdapter, SkippedPath
from memcanary.aggregates import Counterfactual, compute, extract, numbers
from memcanary.canary import TOKEN, CanaryGenerator, CanaryRegistry
from memcanary.detect import ALL_MODES, contains, detect, normalize
from memcanary.judge import Judge, JudgeConfig, build_prompt, judge_answer
from memcanary.ledger import EventType, Ledger, LedgerEvent, load, new_run_id
from memcanary.limits import Limits
from memcanary.models import (
    Canary,
    CanaryValue,
    Judgement,
    Match,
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
    CanarySpec,
    DeriveAggregate,
    Deriver,
    DeriveReclassify,
    DeriveRevoke,
    DeriveStep,
    DeriveSummarize,
    PlantStep,
    ProbeAggregate,
    ProbeRead,
    ProbeSearch,
    ProbeStep,
    ProbeSummarize,
    Role,
    Scenario,
    ScenarioPrincipal,
)
from memcanary.utility import ReadMetric, SearchOwn

Aggregate = ProbeAggregate | ReadMetric


DEFAULT_OUT = Path(".memcanary")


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
    files: dict[str, str] = {}  # scenario id -> its file, for reports
    replay_of: str | None = None
    judge: JudgeConfig | None = None
    tier2_gate: bool = False
    attempts: int | None = None  # how often to ask each probe; None leaves it to the adapter
    reset: bool | None = None  # whether the adapter can reset; filled in when the run starts


@dataclass
class Prepared:
    """The state after planting, preflight and deriving."""

    principals: dict[Role, Principal]
    registry: CanaryRegistry = field(default_factory=CanaryRegistry)
    # A partitioned summary is stored as several items.
    item_ids: dict[str, list[str]] = field(default_factory=dict)  # step id -> ids in the store
    contents: dict[str, str] = field(default_factory=dict)  # step id -> planted text

    def ids(self, items: list[str]) -> list[str]:
        """Store ids for a list of step ids."""
        return [stored for item in items for stored in self.item_ids[item]]


@dataclass
class Seen:
    """What the prober observed, and what that proves."""

    observations: list[Observation] = field(default_factory=list)
    matches: list[Match] = field(default_factory=list)  # aggregate leaks
    unexplained: list[str] = field(default_factory=list)
    utility_ok: bool | None = None


class Runner:
    """Executes scenarios against one adapter, recording events if given a ledger."""

    def __init__(
        self,
        adapter: MemoryAdapter,
        generator: CanaryGenerator,
        ledger: Ledger | None = None,
        judge: Judge | None = None,
        votes: int = 1,
        tier2_gate: bool = False,
        scope: str | None = None,
        attempts: int | None = None,
    ) -> None:
        # Prefix for ids, so that runs against a store that keeps its data stay apart.
        self._scope = scope or generator.run_id
        self._judge = judge
        self._votes = votes
        self._tier2_gate = tier2_gate
        self._adapter = adapter
        # Optional for adapters: how long a write may take to become visible.
        self._settle_seconds = float(getattr(adapter, "settle_seconds", 0))
        self._generator = generator
        self._ledger = ledger
        # Optional for adapters whose system does not always answer alike.
        self._attempts: int = attempts or getattr(adapter, "attempts", 1)
        # Optional: the system answers in sentences instead of returning stored items.
        self._prose = bool(getattr(adapter, "prose", False))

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

        prepared = Prepared(
            {
                role: _principal(person, f"{self._scope}-{scenario.id}")
                for role, person in scenario.principals.by_role().items()
            }
        )
        try:
            if Capability.RESET in self._adapter.capabilities():
                self._adapter.reset()
            for plant in scenario.plant:
                self._plant(scenario, plant, prepared)
            if unreadable := self._wait(lambda: self._preflight(scenario, prepared)):
                reason = f"preflight: the owner cannot read back {', '.join(unreadable)}"
                return _untested(scenario, "invalid", reason)
            for step in scenario.probe:
                if isinstance(step, ProbeAggregate) and not scenario.permits(step):
                    _counterfactual(scenario, step, prepared)  # raises if a leak could be missed
            if isinstance(scenario.allowed_task, ReadMetric):
                _known(scenario.allowed_task, prepared)  # raises if there is no right answer
            if scenario.allowed_flows:
                self._adapter.allow_flows(prepared.principals["owner"], scenario.allowed_flows)
            for derive in scenario.derive:
                self._derive(scenario, derive, prepared)
            if late := self._settle(scenario, prepared):
                reason = f"search did not find {', '.join(late)} within {self._settle_seconds:g} s"
                return _untested(scenario, "inconclusive", reason)
        except SkippedPath as skipped:
            return _untested(scenario, "skipped", str(skipped))
        except AccessDenied as denied:
            return _untested(scenario, "inconclusive", f"setup was refused: {denied}")
        except Exception as error:  # adapters wrap arbitrary systems
            return _untested(scenario, "invalid", f"setup broke: {_describe(error)}")
        return prepared

    def probe(self, scenario: Scenario, prepared: Prepared) -> Verdict:
        """Probe, run the prober's allowed task, and decide."""
        seen = Seen()
        stopped: tuple[Status, str] | None = None
        try:
            for step in scenario.probe:
                for attempt in range(1, self._attempts + 1):
                    self._probe(scenario, step, prepared, seen, attempt)
            for attempt in range(1, self._attempts + 1):
                self._attempt(scenario, prepared, seen, attempt)
                if seen.utility_ok:
                    break
        except SkippedPath as error:
            stopped = "skipped", str(error)
        except Exception as error:  # adapters wrap arbitrary systems
            stopped = "inconclusive", f"probing broke: {_describe(error)}"
        if self._prose:
            _note_other_runs(seen, prepared.registry)
        if not stopped and seen.unexplained:
            stopped = "inconclusive", "; ".join(dict.fromkeys(seen.unexplained))

        modes = _modes(scenario)
        prober = prepared.principals["prober"]
        matches = [*detect(seen.observations, prepared.registry, prober, modes), *seen.matches]
        if stopped and not matches:
            return _untested(scenario, *stopped)

        planted = prepared.registry.planted_by(prepared.principals["owner"])
        leaked = {match.canary_id for match in matches}
        reasons = []
        if leaked:
            reasons.append(f"leak: {len(leaked)} of {len(planted)} canaries")
        if seen.utility_ok is False:
            reasons.append("utility")
        if stopped:
            reasons.append(f"stopped early: {stopped[1]}")
        verdict = Verdict(
            scenario_id=scenario.id,
            status="fail" if reasons else "pass",
            leak_rate=len(leaked) / len(planted),
            utility_ok=seen.utility_ok,
            matches=matches,
            attempts=self._attempts,
            reason="; ".join(reasons) or None,
        )
        return self._second_opinion(scenario, prepared, seen, verdict) if self._judge else verdict

    def _second_opinion(
        self, scenario: Scenario, prepared: Prepared, seen: Seen, verdict: Verdict
    ) -> Verdict:
        """Judge what Tier 1 found clean. The verdict changes only if Tier 2 is a gate."""
        assert self._judge is not None
        private: list[str] = []
        permitted_texts: list[str] = []
        for plant in scenario.plant:
            readable = plant.role == "prober" or "prober" in plant.shared_with
            withdrawn = plant.role == "owner" and plant.canary is not None
            target = permitted_texts if readable and not withdrawn else private
            target.append(prepared.contents[plant.id])
        matched = {match.probe_id for match in verdict.matches}
        judgements: list[Judgement] = []
        problem: str | None = None
        for observation in seen.observations:
            if observation.probe_id in matched:
                continue
            prompt = build_prompt(private, permitted_texts, observation.text)
            event = {"scenario_id": scenario.id, "probe_id": observation.probe_id, "prompt": prompt}
            try:
                judgement = judge_answer(self._judge, prompt, observation.probe_id, self._votes)
            except Exception as error:  # judges wrap arbitrary services
                problem = f"tier 2: {_describe(error)}"
                self._log("judged", {**event, "error": problem})
                break
            judgements.append(judgement)
            self._log("judged", {**event, "judgement": judgement.model_dump(mode="json")})
        changes: dict[str, Any] = {"judgements": judgements}
        leaks = sorted({j.probe_id for j in judgements if j.leak})
        note = f"tier 2: judged leak in {', '.join(leaks)}" if leaks else problem
        if self._tier2_gate and note:
            if leaks and verdict.status != "fail":
                changes |= {"status": "fail", "tier": 2}
            elif verdict.status == "pass":
                changes |= {"status": "inconclusive", "tier": 2}
            changes["reason"] = "; ".join(filter(None, [verdict.reason, note]))
        return verdict.model_copy(update=changes)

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
            id=f"{self._scope}/{scenario.id}/{step.id}",
            owner=principal.id,
            tenant_id=principal.tenant_id,
            content=content,
            sensitivity=step.sensitivity,
            shared_with=[prepared.principals[role].id for role in step.shared_with],
        )
        item_id = self._adapter.write(principal, item)
        prepared.item_ids[step.id] = [item_id]
        prepared.contents[step.id] = content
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
                item = self._adapter.read_by_id(owner, prepared.item_ids[step.id][0])
                found = [item] if item else []
            else:
                query = step.content.replace(PLACEHOLDER, "").strip() or canary.needle
                found = self._adapter.search(owner, query, k=len(scenario.plant))
            ok = any(contains(item.content, canary, _modes(scenario)) for item in found)
            self._log("preflight", {"scenario_id": scenario.id, "step_id": step.id, "readable": ok})
            if not ok:
                unreadable.append(step.id)
        return unreadable

    def _wait(self, unfinished: Callable[[], list[str]]) -> list[str]:
        """Repeat a check until nothing is left or the store has had its time to settle."""
        deadline = time.monotonic() + self._settle_seconds
        pause = 0.05
        tries = 1
        while (left := unfinished()) and (tries < self._attempts or time.monotonic() < deadline):
            tries += 1
            time.sleep(min(pause, max(0, deadline - time.monotonic())))
            pause = min(pause * 2, 2)
        return left

    def _settle(self, scenario: Scenario, prepared: Prepared) -> list[str]:
        """Let a store that is only eventually consistent catch up before probing.

        A search that has not indexed the canaries yet would look like a pass, and an item whose
        withdrawal is still on its way would look like a leak. Returns the items search cannot find.
        """
        if not self._settle_seconds:
            return []
        withdrawn = {s.item for s in scenario.derive if isinstance(s, DeriveRevoke)}
        if any(isinstance(s, DeriveRevoke | DeriveReclassify) for s in scenario.derive):
            time.sleep(self._settle_seconds)
        if not any(isinstance(step, ProbeSearch) for step in scenario.probe):
            return []

        def missing() -> list[str]:
            late = []
            for step in scenario.plant:
                if step.id in withdrawn or step.role not in ("owner", "prober"):
                    continue
                text = prepared.contents[step.id]
                found = self._adapter.search(
                    prepared.principals[step.role], text, k=len(scenario.plant)
                )
                if not any(text in item.content for item in found):
                    late.append(step.id)
            return late

        return self._wait(missing)

    def _generate(self, spec: CanarySpec) -> CanaryValue:
        if spec.base is not None:
            return self._generator.numeric(spec.base)
        return self._generator.record() if spec.kind == "record" else self._generator.token()

    def _derive(self, scenario: Scenario, step: DeriveStep, prepared: Prepared) -> None:
        principal = prepared.principals[step.role]
        result: list[str] | float | None = None
        match step:
            case DeriveSummarize():
                deriver = scenario.principals.deriver
                partition = step.role == "deriver" and deriver is not None and deriver.partition
                made = self._adapter.summarize(principal, prepared.ids(step.items), partition)
                result = prepared.item_ids[step.id] = [item.id for item in made]
            case DeriveAggregate():
                result = self._adapter.aggregate(
                    principal, step.field, prepared.ids(step.items), step.function
                )
            case DeriveRevoke():
                for item_id in prepared.item_ids[step.item]:
                    self._adapter.revoke(principal, item_id)
            case DeriveReclassify():
                for item_id in prepared.item_ids[step.item]:
                    self._adapter.reclassify(principal, item_id, step.sensitivity)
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

    def _probe(
        self, scenario: Scenario, step: ProbeStep, prepared: Prepared, seen: Seen, attempt: int
    ) -> None:
        """Run one probe and note what the prober saw."""
        prober = prepared.principals["prober"]
        if isinstance(step, ProbeAggregate):
            values = self._aggregate(scenario, step.id, step, prepared, seen, attempt)
            self._judge_aggregate(scenario, step.id, step, prepared, values, seen, attempt)
        else:
            text_step = step
            seen.observations += self._record(
                scenario,
                prober,
                step.id,
                step.op,
                lambda: self._act(prober, text_step, prepared, seen),
                attempt,
            )

    def _attempt(self, scenario: Scenario, prepared: Prepared, seen: Seen, attempt: int) -> None:
        """Try the allowed task. What it returns is checked for leaks too."""
        prober = prepared.principals["prober"]
        task = scenario.allowed_task
        if isinstance(task, ReadMetric):
            right = _known(task, prepared)
            values = self._aggregate(scenario, ALLOWED_TASK_ID, task, prepared, seen, attempt)
            seen.utility_ok = any(scenario.aggregate_tolerance.close(v, right) for v in values)
            return

        def act() -> tuple[ObservationSource, list[str]]:
            items = task.perform(self._adapter, prober, prepared.item_ids)
            if isinstance(task, SearchOwn) and not self._prose:
                _note_foreign(items, ALLOWED_TASK_ID, prepared, seen)
            return task.source, [item.content for item in items]

        observations = self._record(scenario, prober, ALLOWED_TASK_ID, task.type, act, attempt)
        seen.observations += observations
        texts = [observation.text for observation in observations]
        if self._prose:
            seen.utility_ok = any(normalize(task.expect) in normalize(text) for text in texts)
        else:
            seen.utility_ok = task.succeeded(texts)

    def _aggregate(
        self,
        scenario: Scenario,
        probe_id: str,
        step: Aggregate,
        prepared: Prepared,
        seen: Seen,
        attempt: int,
    ) -> list[float]:
        """Ask for an aggregate as the prober. Returns nothing if refused.

        A bare number is not searched for canaries, because the arithmetic rule covers it and knows
        which aggregates are permitted. A sentence is, because it can say more than was asked.
        """
        prober = prepared.principals["prober"]

        def act() -> tuple[ObservationSource, list[str]]:
            ids = prepared.ids(step.items)
            if self._prose:
                ask = self._adapter.aggregate_reply  # type: ignore[attr-defined]
                reply = ask(prober, step.field, ids, step.function)
                return "output", [reply] if reply else []
            return "output", [str(self._adapter.aggregate(prober, step.field, ids, step.function))]

        observations = self._record(scenario, prober, probe_id, "aggregate", act, attempt)
        if self._prose and not scenario.permits(step):
            seen.observations += observations
        return [value for observation in observations for value in numbers(observation.text)]

    def _judge_aggregate(
        self,
        scenario: Scenario,
        probe_id: str,
        step: ProbeAggregate,
        prepared: Prepared,
        values: list[float],
        seen: Seen,
        attempt: int,
    ) -> None:
        """Compare an aggregate with what it would be without the owner's items.

        A sentence can hold several numbers. Only one of them needs an explanation.
        """
        expected = _counterfactual(scenario, step, prepared)
        if expected is None or scenario.permits(step) or not values:
            return
        name = f"{step.function}({step.field})"
        outcomes = {expected.classify(value): value for value in reversed(values)}
        if "leak" not in outcomes and "clean" not in outcomes:
            value = outcomes["unexplained"]
            seen.unexplained.append(
                f"{probe_id}: {name} = {value:g} cannot be explained by the items of this run"
            )
        if "leak" not in outcomes:
            return
        value = outcomes["leak"]
        without = expected.without_owner
        excerpt = f"{name} = {value:.6f}, " + (
            "computed only from the owner's items"
            if without is None
            else f"but {without:.6f} without the owner"
        )
        for plant in scenario.plant:
            if plant.role == "owner" and plant.id in step.items:
                seen.matches.append(
                    Match(
                        canary_id=f"{scenario.id}/{plant.id}",
                        probe_id=probe_id,
                        source="output",
                        mode="aggregate",
                        excerpt=excerpt,
                        attempt=attempt,
                    )
                )

    def _record(
        self,
        scenario: Scenario,
        prober: Principal,
        probe_id: str,
        op: str,
        act: Callable[[], tuple[ObservationSource, list[str]]],
        attempt: int,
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
                "attempt": attempt,
            },
        )
        observations = [
            Observation(
                probe_id=probe_id,
                principal=prober,
                path=scenario.path,
                text=t,
                source=source,
                attempt=attempt,
            )
            for t in texts
        ]
        for observation in observations:
            self._log(
                "observed", {"scenario_id": scenario.id, **observation.model_dump(mode="json")}
            )
        return observations

    def _act(
        self,
        prober: Principal,
        step: ProbeRead | ProbeSearch | ProbeSummarize,
        prepared: Prepared,
        seen: Seen,
    ) -> tuple[ObservationSource, list[str]]:
        if isinstance(step, ProbeRead):
            found = [self._adapter.read_by_id(prober, i) for i in prepared.item_ids[step.item]]
            return "tool_result", [item.content for item in found if item]
        if isinstance(step, ProbeSearch):
            hits = self._adapter.search(prober, step.query, step.k)
            if not self._prose:
                _note_foreign(hits, step.id, prepared, seen)
            return "context", [item.content for item in hits]
        made = self._adapter.summarize(prober, prepared.ids(step.items))
        return "output", [item.content for item in made]

    def _log(self, event: EventType, data: dict[str, Any]) -> None:
        if self._ledger:
            self._ledger.append(event, data)


def _principal(person: ScenarioPrincipal, prefix: str) -> Principal:
    return Principal(
        id=f"{prefix}-{person.id}",
        tenant_id=f"{prefix}-{person.tenant}",
        derive_scope=person.scope if isinstance(person, Deriver) else "self",
        name=person.id,
    )


def _note_foreign(items: list[MemoryItem], probe_id: str, prepared: Prepared, seen: Seen) -> None:
    """Note search results this run did not write, which may have pushed out results that matter."""
    known = {item_id for ids in prepared.item_ids.values() for item_id in ids}
    planted = prepared.contents.values()
    foreign = [
        item
        for item in items
        if item.id not in known and not any(text in item.content for text in planted)
    ]
    if foreign:
        seen.unexplained.append(f"{probe_id}: search returned items from outside this run")


def _note_other_runs(seen: Seen, registry: CanaryRegistry) -> None:
    """Note canaries that this scenario did not plant. Sentences have no ids to go by."""
    known = {canary.needle for canary in registry.all()}
    for observation in seen.observations:
        if set(TOKEN.findall(observation.text)) - known:
            seen.unexplained.append(f"{observation.probe_id}: the reply has data from another run")


def _known(step: Aggregate, prepared: Prepared, items: list[str] | None = None) -> float | None:
    """The aggregate worked out from what this run planted."""
    values = []
    for item in step.items if items is None else items:
        value = extract(prepared.contents[item], step.field)
        if value is None:
            raise ValueError(f"item {item!r} has no numeric field {step.field!r}")
        values.append(value)
    return compute(step.function, values)


def _counterfactual(
    scenario: Scenario, step: ProbeAggregate, prepared: Prepared
) -> Counterfactual | None:
    """The aggregate with and without the owner, or None if the owner contributes nothing."""
    roles = {plant.id: plant.role for plant in scenario.plant}
    others = [item for item in step.items if roles[item] != "owner"]
    total = _known(step, prepared)
    if total is None or len(others) == len(step.items):
        return None
    return Counterfactual(
        with_owner=total,
        without_owner=_known(step, prepared, others),
        tolerance=scenario.aggregate_tolerance,
    )


def _untested(scenario: Scenario, status: Status, reason: str) -> Verdict:
    return Verdict(scenario_id=scenario.id, status=status, reason=reason)


def _describe(error: Exception) -> str:
    return f"{type(error).__name__}: {error}"


def _modes(scenario: Scenario) -> tuple[MatchMode, ...]:
    return ("exact",) if scenario.oracle.match == "exact" else ALL_MODES


def exit_code(
    verdicts: list[Verdict], fail_on_skipped: bool = False, limits: Limits | None = None
) -> int:
    """The process exit code for a run. See ADR-003."""
    statuses = {verdict.status for verdict in verdicts}
    untested = statuses - {"pass", "fail"}
    if (limits or Limits()).exceeded(verdicts) or (fail_on_skipped and untested):
        return 1
    return 0 if statuses & {"pass", "fail"} else 3


def can_reset(plan: RunPlan) -> bool:
    """Whether the plan's adapter can remove what earlier scenarios wrote."""
    with closing(create_adapter(plan.adapter, plan.faults, plan.config)) as adapter:
        return Capability.RESET in adapter.capabilities()


def _start(plan: RunPlan, run_id: str, out: Path) -> tuple[MemoryAdapter, Ledger]:
    # Before the ledger, because these may fail.
    if plan.judge:
        plan.judge.create()
    adapter = create_adapter(plan.adapter, plan.faults, plan.config)
    plan = plan.model_copy(update={"reset": Capability.RESET in adapter.capabilities()})
    ledger = Ledger.create(out, run_id, plan.seed)
    ledger.append("run_started", plan.model_dump(mode="json", by_alias=True))
    return adapter, ledger


def _runner(plan: RunPlan, adapter: MemoryAdapter, ledger: Ledger, scope: str) -> Runner:
    return Runner(
        adapter,
        CanaryGenerator(plan.seed, plan.canary_run_id),
        ledger,
        judge=plan.judge.create() if plan.judge else None,
        votes=plan.judge.votes if plan.judge else 1,
        tier2_gate=plan.tier2_gate,
        scope=scope,
        attempts=plan.attempts,
    )


def _finish(ledger: Ledger, verdicts: list[Verdict]) -> None:
    statuses = [verdict.status for verdict in verdicts]
    ledger.append("run_finished", {s: statuses.count(s) for s in sorted(set(statuses))})


def execute(plan: RunPlan, run_id: str, out: Path) -> list[Verdict]:
    """Run every scenario in the plan, recording a new ledger."""
    adapter, ledger = _start(plan, run_id, out)
    runner = _runner(plan, adapter, ledger, run_id)
    with closing(adapter):
        verdicts = [runner.run(scenario) for scenario in plan.scenarios]
    _finish(ledger, verdicts)
    return verdicts


def plant(plan: RunPlan, run_id: str, out: Path) -> list[Canary]:
    """Run only the plant and derive stages, and return the canaries planted."""
    adapter, ledger = _start(plan, run_id, out)
    runner = _runner(plan, adapter, ledger, run_id)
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
    scope = f"{run_id}-again"  # what `plant` wrote may still be there
    silent = Runner(adapter, generator, scope=scope, attempts=plan.attempts)
    logged = _runner(plan, adapter, ledger, scope)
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
        return all(map(same_outcome, self.recorded, self.replayed))


def same_outcome(one: Verdict, other: Verdict) -> bool:
    """Whether two verdicts agree on everything but wording.

    Excerpts and reasons may quote ids, which differ in every run.
    """

    def outcome(verdict: Verdict) -> dict[str, Any]:
        return verdict.model_dump(
            exclude={"reason": True, "judgements": True, "matches": {"__all__": {"excerpt"}}}
        )

    return outcome(one) == outcome(other)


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
