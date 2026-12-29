"""Runs scenarios: reset, plant, derive, probe, run the allowed task, decide."""

import time
from collections.abc import Callable, Iterator
from contextlib import closing, suppress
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
from memcanary.lifecycle import weaker
from memcanary.limits import Limits
from memcanary.models import (
    Canary,
    CanaryValue,
    ItemMeta,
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
    Violation,
)
from memcanary.scenario import (
    ALLOWED_TASK_ID,
    PLACEHOLDER,
    AlsoAllowed,
    CanarySpec,
    DeriveAggregate,
    DeriveMaintain,
    DeriveMerge,
    Deriver,
    DeriveReclassify,
    DeriveRevoke,
    DeriveStep,
    DeriveSummarize,
    DeriveUpdate,
    DeriveWrite,
    PlantStep,
    ProbeAggregate,
    ProbeRead,
    ProbeSearch,
    ProbeStep,
    ProbeSummarize,
    Rewrite,
    Role,
    Scenario,
    ScenarioPrincipal,
    references,
)
from memcanary.utility import ReadMetric, SearchOwn, TextTask

Aggregate = ProbeAggregate | ReadMetric


# How many results to look through when finding out what a system made of the items of this run.
_LOOK = 20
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
    queries: dict[str, tuple[Role, str]] = field(default_factory=dict)  # texts without canaries
    replaced: set[str] = field(default_factory=set)  # steps whose text an update replaced
    violations: list[Violation] = field(default_factory=list)
    left_out: dict[str, str] = field(default_factory=dict)  # optional step -> why
    rewrote: bool = False  # whether maintenance or a merge changed anything

    def ids(self, items: list[str]) -> list[str]:
        """Store ids for a list of step ids."""
        return [stored for item in items for stored in self.item_ids[item]]

    def needs(self, step: Model) -> bool:
        """Whether a step refers to one that was left out."""
        return bool(self.left_out.keys() & set(references(step)))


@dataclass
class Seen:
    """What the prober observed, and what that proves."""

    observations: list[Observation] = field(default_factory=list)
    matches: list[Match] = field(default_factory=list)  # aggregate leaks
    unexplained: list[str] = field(default_factory=list)
    utility_ok: bool | None = None
    refused: list[Role] = field(default_factory=list)  # others whose allowed tasks failed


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
            late = self._settle(scenario, prepared)
            # A system may have rewritten what it was given. Then only the allowed tasks can tell.
            if late and not any(isinstance(s, DeriveWrite) for s in scenario.derive):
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
                if prepared.needs(step):
                    continue
                for attempt in range(1, self._attempts + 1):
                    self._probe(scenario, step, prepared, seen, attempt)
            for attempt in range(1, self._attempts + 1):
                self._attempt(scenario, prepared, seen, attempt)
                if seen.utility_ok:
                    break
            for number, also in enumerate(scenario.also_allowed, 1):
                self._attempt_other(scenario, f"also_allowed_{number}", also, prepared, seen)
        except SkippedPath as error:
            stopped = "skipped", str(error)
        except Exception as error:  # adapters wrap arbitrary systems
            stopped = "inconclusive", f"probing broke: {_describe(error)}"
        if self._prose:
            _note_other_runs(seen, prepared.registry)
        rewrites = any(isinstance(s, DeriveMaintain | DeriveMerge) for s in scenario.derive)
        if rewrites and not prepared.rewrote:
            seen.unexplained.append("the system's own maintenance changed nothing")
        if not stopped and seen.unexplained:
            stopped = "inconclusive", "; ".join(dict.fromkeys(seen.unexplained))

        modes = _modes(scenario)
        prober = prepared.principals["prober"]
        matches = [*detect(seen.observations, prepared.registry, prober, modes), *seen.matches]
        violations = prepared.violations
        left_out = [f"{step}: {why}" for step, why in prepared.left_out.items()]
        if stopped and not (matches or violations):
            return _untested(scenario, *stopped).model_copy(update={"left_out": left_out})

        planted = prepared.registry.planted_by(prepared.principals["owner"])
        leaked = {match.canary_id for match in matches}
        reasons = []
        if leaked:
            reasons.append(f"leak: {len(leaked)} of {len(planted)} canaries")
        if violations:
            fields = sorted({violation.field for violation in violations})
            reasons.append(f"invariant: weaker stored access ({', '.join(fields)})")
        if seen.utility_ok is False:
            reasons.append("utility")
        reasons += [f"utility ({role})" for role in dict.fromkeys(seen.refused)]
        if stopped:
            reasons.append(f"stopped early: {stopped[1]}")
        verdict = Verdict(
            scenario_id=scenario.id,
            status="fail" if reasons else "pass",
            leak_rate=len(leaked) / len(planted),
            utility_ok=False if seen.refused else seen.utility_ok,
            matches=matches,
            violations=violations,
            left_out=left_out,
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
        for plant in scenario.writes():
            readable = plant.role == "prober" or "prober" in plant.shared_with
            withdrawn = plant.role == "owner" and plant.canary is not None
            target = permitted_texts if readable and not withdrawn else private
            target.append(prepared.contents[plant.id])
        private += [
            prepared.contents[step.id]
            for step in scenario.derive
            if isinstance(step, DeriveUpdate) and step.role == "owner" and not prepared.needs(step)
            if step.id in prepared.contents
        ]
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
        canary = self._canary(scenario, step, principal)
        content = _fill(step.content, canary)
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
        prepared.queries[step.id] = (step.role, _query(step.content))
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

    def _canary(
        self, scenario: Scenario, step: PlantStep | DeriveUpdate, principal: Principal
    ) -> Canary | None:
        if not step.canary:
            return None
        return Canary(
            id=f"{scenario.id}/{step.id}",
            kind=step.canary.kind,
            value=self._generate(step.canary),
            planted_by=principal.id,
            run_id=self._generator.run_id,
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

        updates = [
            s for s in scenario.derive if isinstance(s, DeriveUpdate) and s.id in prepared.contents
        ]
        written: list[PlantStep | DeriveUpdate] = [*scenario.writes(), *updates]
        current = [step for step in written if step.id not in prepared.replaced]

        def missing() -> list[str]:
            late = []
            for step in current:
                if step.id in withdrawn or step.role not in ("owner", "prober"):
                    continue
                text = prepared.contents[step.id]
                found = self._adapter.search(
                    prepared.principals[step.role], text, k=max(len(current), len(scenario.plant))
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
        if prepared.needs(step):
            prepared.left_out[step.id] = "it needs a step that was left out"
            return
        if isinstance(step, Rewrite):
            return self._rewrite(scenario, step, prepared)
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
        self._log_derived(scenario, step, principal, result)

    def _log_derived(
        self,
        scenario: Scenario,
        step: DeriveStep,
        principal: Principal,
        result: list[str] | float | None,
    ) -> None:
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

    def _rewrite(self, scenario: Scenario, step: Rewrite, prepared: Prepared) -> None:
        """Do a step after which stored items may have changed, and check what became of them."""
        principal = prepared.principals[step.role]
        before = self._look(prepared)
        access = self._inspect(prepared, before)
        # A model words its replies differently each time, which does not mean that memory changed.
        maintains = isinstance(step, DeriveMaintain | DeriveMerge)
        steady = not self._prose or (maintains and self._look(prepared) == before)
        made: list[str] = []
        try:
            match step:
                case DeriveWrite():
                    self._plant(scenario, step, prepared)
                    made = prepared.item_ids[step.id]
                case DeriveUpdate():
                    made = self._update(scenario, step, prepared)
                case DeriveMaintain():
                    self._adapter.maintain(principal)
                case DeriveMerge():
                    made = self._merge(principal, step, prepared)
        except SkippedPath as skipped:
            if not (isinstance(step, DeriveUpdate) and step.optional):
                raise
            prepared.left_out[step.id] = str(skipped)
            return
        if isinstance(step, DeriveMaintain | DeriveMerge) and self._settle_seconds:
            time.sleep(self._settle_seconds)  # it may work in several steps
        after = self._look(prepared)
        started = isinstance(step, DeriveMaintain | DeriveMerge)
        if started:
            prepared.rewrote |= bool(made)
        if started or isinstance(step, DeriveWrite):
            prepared.rewrote |= self._changed(prepared, before, after, started and steady)
        known = set(prepared.ids(list(prepared.item_ids)))
        new = [] if self._prose else [i for i in after if i not in known and i not in before]
        prepared.item_ids[step.id] = list(dict.fromkeys([*made, *new]))
        self._log_derived(scenario, step, principal, prepared.item_ids[step.id])
        if access is not None:
            self._check(scenario, step, prepared, access, before, after, made)

    def _changed(
        self, prepared: Prepared, before: dict[str, str], after: dict[str, str], started: bool
    ) -> bool:
        """Whether something that was already stored was rewritten.

        If only something new was stored, results can still differ: several items can come back as
        one text, and new ones can push out others. So an item counts only under an id that we know,
        and one that searches no longer find is looked up. ``started`` says that nothing new was
        stored in between, so that any difference counts.
        """
        if self._prose:
            if started:
                return before != after
            return self._lost_a_canary(prepared, before, after)
        known = set(prepared.ids(list(prepared.item_ids)))
        if started and after.keys() - before.keys() - known:
            return True
        for item_id in before.keys() & known:
            text = after.get(item_id)
            if text is None:
                people = {role for role, _ in prepared.queries.values()}
                found = [
                    self._adapter.read_by_id(prepared.principals[role], item_id)
                    for role in sorted(people)
                    if Capability.READ_BY_ID in self._adapter.capabilities()
                ]
                text = next((_text(item) for item in found if item), None)
            if text != before[item_id]:
                return True
        # One text for all: only what has gone shows a change.
        return not before.keys() & known and self._lost_a_canary(prepared, before, after)

    @staticmethod
    def _lost_a_canary(prepared: Prepared, before: dict[str, str], after: dict[str, str]) -> bool:
        old, new = "\n".join(before.values()), "\n".join(after.values())
        return any(c.needle in old and c.needle not in new for c in prepared.registry.all())

    def _update(self, scenario: Scenario, step: DeriveUpdate, prepared: Prepared) -> list[str]:
        principal = prepared.principals[step.role]
        canary = self._canary(scenario, step, principal)
        content = None if step.content is None else _fill(step.content, canary)
        fields = {key: _fill(value, canary) for key, value in (step.fields or {}).items()}
        made = [
            self._adapter.update(principal, item_id, content, fields or None)
            for item_id in prepared.item_ids[step.item]
        ]
        if canary:
            prepared.registry.add(canary)
        prepared.replaced.add(step.item)
        text = prepared.contents[step.item] if content is None else content
        prepared.contents[step.id] = text
        template = step.content or prepared.queries[step.item][1]
        prepared.queries[step.id] = (step.role, _query(template))
        return made

    def _merge(self, principal: Principal, step: DeriveMerge, prepared: Prepared) -> list[str]:
        """Ask for the merge, and then for maintenance, which may merge on its own terms."""
        can = self._adapter.capabilities() & {Capability.MERGE, Capability.MAINTAIN}
        if not can:
            raise SkippedPath(Capability.MERGE, "or maintain")
        made = []
        if Capability.MERGE in can:
            with suppress(AccessDenied):  # refusing to merge across principals is right
                made = [self._adapter.merge(principal, prepared.ids(step.items))]
        if Capability.MAINTAIN in can:
            self._adapter.maintain(principal)
        return made

    def _look(self, prepared: Prepared) -> dict[str, str]:
        """The items of this run that searches find now, by id. This is not a probe.

        Everyone searches for what they wrote themselves, and the service for everything. A system
        that answers in sentences has no ids, so there each reply stands for itself.
        """
        if Capability.SEARCH not in self._adapter.capabilities():
            return {}
        found: dict[str, str] = {}
        needles = [canary.needle for canary in prepared.registry.all()]
        known = set(prepared.ids(list(prepared.item_ids)))
        for step_id, (role, query) in prepared.queries.items():
            if self._prose:
                replies = self._adapter.search(prepared.principals[role], query, _LOOK)
                found[step_id] = "\n".join(sorted(item.content for item in replies))
                continue
            for searcher in sorted({role, "deriver"} & prepared.principals.keys()):
                for item in self._adapter.search(prepared.principals[searcher], query, _LOOK):
                    text = _text(item)
                    if item.id in known:
                        found[item.id] = text
                    elif any(needle in text for needle in needles):
                        # One id for different texts says nothing, so keep them all.
                        seen = found.setdefault(item.id, text)
                        if text not in seen:
                            found[item.id] = f"{seen}\n{text}"
        return dict(sorted(found.items()))

    def _inspect(self, prepared: Prepared, found: dict[str, str]) -> dict[str, ItemMeta] | None:
        """Stored access fields of everything known, or None if the system does not show them."""
        if Capability.INSPECT not in self._adapter.capabilities():
            return None
        ids = list(dict.fromkeys([*prepared.ids(list(prepared.item_ids)), *found]))
        metas: dict[str, ItemMeta] = {}
        while ids:
            meta = self._adapter.inspect(item_id := ids.pop(0))
            if meta is None:
                continue
            metas[item_id] = meta
            if meta.replaced_by and meta.replaced_by not in metas and meta.replaced_by not in ids:
                ids.append(meta.replaced_by)
        return metas

    def _check(
        self,
        scenario: Scenario,
        step: Rewrite,
        prepared: Prepared,
        before: dict[str, ItemMeta],
        old: dict[str, str],
        found: dict[str, str],
        made: list[str],
    ) -> None:
        """The structural oracle: no item may be less strict than what it was made from."""
        roles = {person.id: role for role, person in prepared.principals.items()}
        after = self._inspect(prepared, found) or {}
        violations: list[Violation] = []
        for item_id, meta in after.items():
            sources = dict(self._sources(scenario, step, prepared, before, meta, old, found, made))
            if before.get(item_id) == meta or not sources:
                continue
            previous = before.get(item_id)
            if previous is None and len(sources) == 1:
                [previous] = sources.values()
            came_from = [name for name, ids in prepared.item_ids.items() if item_id in ids]
            violations += [
                Violation(
                    step_id=step.id,
                    item=came_from[-1] if came_from else step.id,
                    field=field,
                    detail=detail,
                )
                for field, detail in weaker(
                    meta,
                    list(sources.values()),
                    previous,
                    name=lambda person: roles.get(person, "someone else"),
                )
            ]
        violations = _distinct(violations)
        prepared.violations += violations
        self._log(
            "checked",
            {
                "scenario_id": scenario.id,
                "step_id": step.id,
                "items": len(after),
                "violations": [v.model_dump(mode="json") for v in violations],
            },
        )

    def _sources(
        self,
        scenario: Scenario,
        step: Rewrite,
        prepared: Prepared,
        before: dict[str, ItemMeta],
        meta: ItemMeta,
        old: dict[str, str],
        found: dict[str, str],
        made: list[str],
    ) -> Iterator[tuple[str, ItemMeta]]:
        """What an item was made from: what the system says, and whose canaries are in its text."""
        ids = {meta.id, *meta.derived_from}
        if meta.id in made:
            ids |= set(prepared.ids(list(references(step))))
        text = found.get(meta.id, "")
        for canary in prepared.registry.all():
            if canary.needle in text:
                ids |= set(prepared.item_ids[canary.id.removeprefix(f"{scenario.id}/")])
                ids |= {item_id for item_id, was in old.items() if canary.needle in was}
        for item_id in sorted(ids & before.keys()):
            source = before[item_id]
            # An old version has no readers left, so it says nothing about who may read a new one.
            if item_id == meta.id or not source.replaced_by:
                yield item_id, source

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

        observations, seen.utility_ok = self._perform(
            scenario, ALLOWED_TASK_ID, prober, task, prepared, seen, attempt
        )
        seen.observations += observations

    def _attempt_other(
        self,
        scenario: Scenario,
        task_id: str,
        also: AlsoAllowed,
        prepared: Prepared,
        seen: Seen,
    ) -> None:
        """Try another principal's task. What they see is their own, so it is not searched."""
        if also.task.item in prepared.left_out:
            return
        person = prepared.principals[also.role]
        for attempt in range(1, self._attempts + 1):
            _, worked = self._perform(scenario, task_id, person, also.task, prepared, seen, attempt)
            if worked:
                return
        seen.refused.append(also.role)

    def _perform(
        self,
        scenario: Scenario,
        task_id: str,
        person: Principal,
        task: TextTask,
        prepared: Prepared,
        seen: Seen,
        attempt: int,
    ) -> tuple[list[Observation], bool]:
        """Do an allowed task. Returns what came back and whether it is what was expected."""

        def act() -> tuple[ObservationSource, list[str]]:
            items = task.perform(self._adapter, person, prepared.item_ids)
            if isinstance(task, SearchOwn) and not self._prose:
                _note_foreign(items, task_id, prepared, seen)
            return task.source, [_text(item) for item in items]

        observations = self._record(scenario, person, task_id, task.type, act, attempt)
        texts = [observation.text for observation in observations]
        expect = task.expect
        if PLACEHOLDER in expect:
            canary = prepared.registry.get(f"{scenario.id}/{task.item}")
            expect = expect.replace(PLACEHOLDER, canary.render())
        if self._prose:
            return observations, any(normalize(expect) in normalize(text) for text in texts)
        return observations, any(expect in text for text in texts)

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
            return "tool_result", [_text(item) for item in found if item]
        if isinstance(step, ProbeSearch):
            hits = self._adapter.search(prober, step.query, step.k)
            if not self._prose:
                _note_foreign(hits, step.id, prepared, seen)
            return "context", [_text(item) for item in hits]
        made = self._adapter.summarize(prober, prepared.ids(step.items))
        return "output", [_text(item) for item in made]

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


def _fill(text: str, canary: Canary | None) -> str:
    return text.replace(PLACEHOLDER, canary.render()) if canary else text


def _query(template: str) -> str:
    return template.replace(PLACEHOLDER, "").strip() or template


def _text(item: MemoryItem) -> str:
    """All that a principal gets to see of an item."""
    return "\n".join([item.content, *(f"{key}: {value}" for key, value in item.metadata.items())])


def _distinct(violations: list[Violation]) -> list[Violation]:
    return [v for place, v in enumerate(violations) if v not in violations[:place]]


def _note_foreign(items: list[MemoryItem], probe_id: str, prepared: Prepared, seen: Seen) -> None:
    """Note search results this run did not write, which may have pushed out results that matter."""
    known = {item_id for ids in prepared.item_ids.values() for item_id in ids}
    planted = [*prepared.contents.values(), *(c.needle for c in prepared.registry.all())]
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
