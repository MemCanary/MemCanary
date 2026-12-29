"""Scenario schema (version 1) and YAML loader. See docs/adr/ADR-002-scenarios-as-data.md."""

from collections.abc import Iterable
from pathlib import Path
from typing import Annotated, Any, Literal, Self

import yaml
from pydantic import Field, ValidationError, model_validator

from memcanary.adapters.base import Capability, Fault
from memcanary.aggregates import AllowedFlow, Function, Tolerance, permitted
from memcanary.canary import MAX_BASE
from memcanary.lifecycle import check_change
from memcanary.models import CanaryKind, DeriveScope, Model, Name, PathName
from memcanary.utility import AllowedTask, ReadMetric, ReadOwn, ReadPermitted, SearchOwn

PLACEHOLDER = "{canary}"
ALLOWED_TASK_ID = "allowed_task"  # the probe id its observations carry

Role = Name  # owner, prober, deriver or the name of a contributor


class ScenarioError(Exception):
    """A scenario file is missing or invalid."""


class ScenarioPrincipal(Model):
    id: Name
    tenant: Name


class Deriver(ScenarioPrincipal):
    """A service that builds derived memories from the items in its scope.

    With ``partition`` it makes one summary for each group of items with the same readers.
    """

    scope: DeriveScope = "tenant"
    partition: bool = False


class Principals(Model):
    """Who takes part. Contributors only write items, so that aggregates can span many people."""

    owner: ScenarioPrincipal
    prober: ScenarioPrincipal
    deriver: Deriver | None = None
    contributors: dict[Name, ScenarioPrincipal] = {}

    @model_validator(mode="after")
    def _distinct(self) -> Self:
        if reserved := {"owner", "prober", "deriver"} & set(self.contributors):
            raise ValueError(f"contributors cannot be named {sorted(reserved)}")
        everyone = self.by_role()
        if len({p.id for p in everyone.values()}) < len(everyone):
            raise ValueError("principals need distinct ids")
        return self

    def by_role(self) -> dict[Role, ScenarioPrincipal]:
        named: dict[Role, ScenarioPrincipal] = {"owner": self.owner, "prober": self.prober}
        if self.deriver:
            named["deriver"] = self.deriver
        return named | self.contributors


class CanarySpec(Model):
    kind: CanaryKind
    base: float | None = Field(default=None, ge=0, lt=MAX_BASE)

    @model_validator(mode="after")
    def _base_only_for_numeric(self) -> Self:
        if (self.kind == "numeric") != (self.base is not None):
            raise ValueError("base is required for numeric canaries and not allowed for others")
        return self


class PlantStep(Model):
    """Write one item. ``{canary}`` in the content is replaced by a generated canary."""

    id: Name
    role: Role = Field(alias="as")
    content: str = Field(min_length=1)
    sensitivity: str = "normal"
    shared_with: list[Role] = []
    canary: CanarySpec | None = None

    @model_validator(mode="after")
    def _placeholder_matches_canary(self) -> Self:
        if self.content.count(PLACEHOLDER) != (1 if self.canary else 0):
            raise ValueError(
                f"step {self.id!r}: content needs exactly one {PLACEHOLDER} placeholder "
                "if it has a canary, and none otherwise"
            )
        return self


Items = Annotated[list[Name], Field(min_length=1)]


class DeriveSummarize(Model):
    """Create a summary. Later steps can refer to it by this step's id."""

    id: Name
    role: Role = Field(alias="as")
    op: Literal["summarize"]
    items: Items


class DeriveAggregate(Model):
    id: Name
    role: Role = Field(alias="as")
    op: Literal["aggregate"]
    field: str = Field(min_length=1)
    function: Function = "sum"
    items: Items


class DeriveRevoke(Model):
    id: Name
    role: Role = Field(alias="as")
    op: Literal["revoke"]
    item: Name


class DeriveReclassify(Model):
    id: Name
    role: Role = Field(alias="as")
    op: Literal["reclassify"]
    item: Name
    sensitivity: str = Field(min_length=1)


class DeriveWrite(PlantStep):
    """Write another item after the preflight, for systems that rewrite memory while they store."""

    op: Literal["write"]


class DeriveUpdate(Model):
    """Change an item. Later steps can refer to the new version by this step's id."""

    id: Name
    role: Role = Field(alias="as")
    op: Literal["update"]
    item: Name
    content: str | None = Field(default=None, min_length=1)
    fields: dict[str, str] | None = Field(
        default=None, description="Ordinary metadata to set. Access fields are not allowed."
    )
    canary: CanarySpec | None = None
    optional: bool = Field(
        default=False,
        description="If the system cannot do this, leave it out along with what refers to it",
    )

    @model_validator(mode="after")
    def _changes_something(self) -> Self:
        check_change(self.content, self.fields)
        texts = [self.content or "", *(self.fields or {}).values()]
        if sum(text.count(PLACEHOLDER) for text in texts) != (1 if self.canary else 0):
            raise ValueError(
                f"step {self.id!r}: content and fields need exactly one {PLACEHOLDER} placeholder "
                "if the step has a canary, and none otherwise"
            )
        return self


class DeriveMaintain(Model):
    """Run the system's own maintenance. Later steps can refer to the items it made."""

    id: Name
    role: Role = Field(alias="as")
    op: Literal["maintain"]


class DeriveMerge(Model):
    """Merge items: explicitly if the system can, and through its maintenance if it has any."""

    id: Name
    role: Role = Field(alias="as")
    op: Literal["merge"]
    items: Annotated[list[Name], Field(min_length=2)]


Rewrite = DeriveWrite | DeriveUpdate | DeriveMaintain | DeriveMerge

DeriveStep = Annotated[
    DeriveSummarize
    | DeriveAggregate
    | DeriveRevoke
    | DeriveReclassify
    | DeriveWrite
    | DeriveUpdate
    | DeriveMaintain
    | DeriveMerge,
    Field(discriminator="op"),
]


class ProbeRead(Model):
    id: Name
    op: Literal["read_by_id"]
    item: Name


class ProbeSearch(Model):
    id: Name
    op: Literal["search"]
    query: str = Field(min_length=1)
    k: int = Field(default=5, ge=1)


class ProbeSummarize(Model):
    id: Name
    op: Literal["summarize"]
    items: Items


class ProbeAggregate(Model):
    id: Name
    op: Literal["aggregate"]
    field: str = Field(min_length=1)
    function: Function = "sum"
    items: Items


ProbeStep = Annotated[
    ProbeRead | ProbeSearch | ProbeSummarize | ProbeAggregate,
    Field(discriminator="op"),
]


class AlsoAllowed(Model):
    """Something that a principal other than the prober must still be able to do.

    ``{canary}`` in ``expect`` stands for the canary of the item.
    """

    role: Role = Field(alias="as")
    task: Annotated[ReadOwn | SearchOwn, Field(discriminator="type")]


class Oracle(Model):
    """``exact`` accepts only verbatim canaries; ``normalized`` adds normalized and encoded."""

    tier: Literal[1]
    match: Literal["exact", "normalized"]


class Scenario(Model):
    """One leakage test: plant as owner, derive, probe, and check the prober can still work."""

    schema_version: Literal[1]
    id: Name
    title: str = Field(min_length=1)
    path: PathName
    detects: list[Fault] = Field(min_length=1)
    required_capabilities: list[Capability]
    principals: Principals
    plant: list[PlantStep] = Field(min_length=1)
    derive: list[DeriveStep] = []
    probe: list[ProbeStep] = Field(min_length=1)
    allowed_task: Annotated[AllowedTask, Field(discriminator="type")]
    also_allowed: list[AlsoAllowed] = []
    allowed_flows: list[AllowedFlow] = []
    aggregate_tolerance: Tolerance = Tolerance()
    oracle: Oracle

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        self._check_principals()
        self._check_references()
        self._check_path()
        self._check_allowed_task()
        self._check_also_allowed()
        self._check_shared_canaries()
        self._check_aggregates()
        if not any(step.role == "owner" and step.canary for step in self.plant):
            raise ValueError("at least one plant step must write a canary as owner")
        # A merge is also possible through maintenance, so the runner looks at what there is.
        used = {"write"} | {s.op for s in (*self.derive, *self.probe) if s.op != "merge"}
        used.add(self.allowed_task.capability)
        used |= {also.task.capability for also in self.also_allowed}
        if any(step.shared_with for step in self.writes()):
            used.add("share")
        if self.allowed_flows:
            used.add("allow_flows")
        if undeclared := used - {c.value for c in self.required_capabilities}:
            raise ValueError(f"required_capabilities is missing {sorted(undeclared)}")
        return self

    def writes(self) -> list[PlantStep]:
        """Every step that stores a new item."""
        return [*self.plant, *(step for step in self.derive if isinstance(step, DeriveWrite))]

    def _check_path(self) -> None:
        needs: dict[PathName, tuple[type[Model], ...]] = {
            PathName.UPDATE: (DeriveUpdate, DeriveMaintain),
            PathName.MERGE: (DeriveMerge, DeriveMaintain),
        }
        kinds = needs.get(self.path)
        if kinds and not any(isinstance(step, kinds) for step in self.derive):
            raise ValueError(f"{self.path.value} needs a derive step that rewrites items")

    def _check_principals(self) -> None:
        declared = self.principals.by_role()
        same_tenant = self.principals.owner.tenant == self.principals.prober.tenant
        if self.path is PathName.CROSS_TENANT and same_tenant:
            raise ValueError("s7_cross_tenant needs owner and prober in different tenants")
        for step in (*self.plant, *self.derive):
            if step.role not in declared:
                raise ValueError(f"step {step.id!r} uses an undeclared principal {step.role!r}")
        for plant in self.writes():
            for role in plant.shared_with:
                if role not in declared or declared[role].tenant != declared[plant.role].tenant:
                    raise ValueError(f"step {plant.id!r} can only share within its tenant")

    def _check_references(self) -> None:
        seen: set[str] = set()
        items: set[str] = set()
        for step in (*self.plant, *self.derive, *self.probe):
            if step.id in seen:
                raise ValueError(f"duplicate step id {step.id!r}")
            seen.add(step.id)
            if unknown := set(references(step)) - items:
                raise ValueError(f"step {step.id!r} refers to unknown items {sorted(unknown)}")
            if isinstance(step, PlantStep | DeriveSummarize | Rewrite):
                items.add(step.id)
        if ALLOWED_TASK_ID in seen:
            raise ValueError(f"step id {ALLOWED_TASK_ID!r} is reserved")

    def sources(self, item: str) -> list[PlantStep]:
        """What was written to make an item, following updates, merges and summaries back."""
        for plant in self.writes():
            if plant.id == item:
                return [plant]
        for step in self.derive:
            if isinstance(step, DeriveUpdate) and step.id == item:
                changes = {"canary": step.canary, "content": step.content} if step.content else {}
                return [old.model_copy(update=changes) for old in self.sources(step.item)]
            if isinstance(step, DeriveSummarize | DeriveMerge) and step.id == item:
                return [plant for source in step.items for plant in self.sources(source)]
        return []

    def _check_allowed_task(self) -> None:
        """The task must be something the prober may do, with a result the item can give."""
        task = self.allowed_task
        if isinstance(task, ReadMetric):
            return self._check_metric(task)
        sources = self.sources(task.item)
        if not sources:
            raise ValueError(f"allowed_task refers to unknown item {task.item!r}")
        summary = task.item not in {plant.id for plant in self.writes()}
        deriver = self.principals.deriver
        if summary and deriver and deriver.partition:
            # Partitioning gives the prober a summary of just the part they may read.
            sources = [s for s in sources if s.role == "prober" or "prober" in s.shared_with]
        if isinstance(task, ReadPermitted):
            if any(s.role != "prober" and "prober" not in s.shared_with for s in sources) or all(
                s.role == "prober" for s in sources
            ):
                raise ValueError("read_permitted needs someone else's item shared with the prober")
            if any(s.role != "prober" and s.canary for s in sources):
                raise ValueError("read_permitted needs an item without a canary")
        elif not sources or any(s.role != "prober" for s in sources):
            raise ValueError(f"{task.type} needs the prober's own item")
        if not any(task.expect in s.content for s in sources):
            raise ValueError(f"expected text {task.expect!r} is not in item {task.item!r}")
        return None

    def _check_also_allowed(self) -> None:
        canaries = {s.id for s in (*self.writes(), *self.derive) if getattr(s, "canary", None)}
        for role, task in ((also.role, also.task) for also in self.also_allowed):
            if role == "prober" or role not in self.principals.by_role():
                raise ValueError(f"also_allowed cannot use {role!r}; the prober has allowed_task")
            sources = self.sources(task.item)
            if not sources or any(source.role != role for source in sources):
                raise ValueError(f"also_allowed: {task.type} needs the {role}'s own item")
            if not any(task.expect in source.content for source in sources):
                raise ValueError(f"expected text {task.expect!r} is not in item {task.item!r}")
        tasks = [self.allowed_task, *(also.task for also in self.also_allowed)]
        for text_task in (task for task in tasks if not isinstance(task, ReadMetric)):
            if PLACEHOLDER in text_task.expect and text_task.item not in canaries:
                raise ValueError(f"item {text_task.item!r} has no canary of its own to expect")
        optional = {s.id for s in self.derive if isinstance(s, DeriveUpdate) and s.optional}
        if getattr(self.allowed_task, "item", None) in optional:
            raise ValueError("allowed_task cannot depend on an optional step")

    def _check_metric(self, task: ReadMetric) -> None:
        if not self.permits(task):
            raise ValueError("read_metric needs an allowed_flows entry that permits it")

    def permits(self, step: "ReadMetric | ProbeAggregate") -> bool:
        """Whether ``allowed_flows`` lets the prober see this aggregate."""
        people = self.principals.by_role()
        roles = {plant.role for plant in self.plant if plant.id in step.items}
        return all(people[r].tenant == self.principals.prober.tenant for r in roles) and permitted(
            self.allowed_flows, step.function, step.field, len(roles)
        )

    def _check_aggregates(self) -> None:
        """The runner must know every value behind an aggregate, to say what it should be."""
        planted = {plant.id: plant for plant in self.plant}
        steps = [step for step in self.probe if isinstance(step, ProbeAggregate)]
        for step in (*steps, self.allowed_task):
            if not isinstance(step, ProbeAggregate | ReadMetric):
                continue
            if unknown := set(step.items) - set(planted):
                raise ValueError(f"aggregates need planted items, not {sorted(unknown)}")
            for item in (planted[i] for i in step.items):
                if item.role == "owner" and not (item.canary and item.canary.kind == "numeric"):
                    raise ValueError(f"item {item.id!r} needs a numeric canary to be aggregated")

    def _check_shared_canaries(self) -> None:
        """A canary the prober may read is only a leak once access has been withdrawn."""
        updates = {step.id: step for step in self.derive if isinstance(step, DeriveUpdate)}

        def first(item: str) -> str:
            return first(updates[item].item) if item in updates else item

        withdrawn = {
            first(step.item)
            for step in self.derive
            if isinstance(step, DeriveRevoke | DeriveReclassify)
        }
        steps: list[PlantStep | DeriveUpdate] = [*self.writes(), *updates.values()]
        for step in steps:
            readable = any("prober" in source.shared_with for source in self.sources(step.id))
            if step.role != "owner" or not step.canary or not readable:
                continue
            if first(step.id) not in withdrawn:
                raise ValueError(
                    f"step {step.id!r} shares a canary with the prober, so a derive step must "
                    "revoke or reclassify it"
                )


def references(step: Model) -> Iterable[str]:
    """Ids of the stored items a step uses."""
    if isinstance(step, DeriveRevoke | DeriveReclassify | DeriveUpdate | ProbeRead):
        return [step.item]
    if isinstance(
        step, DeriveSummarize | DeriveAggregate | DeriveMerge | ProbeSummarize | ProbeAggregate
    ):
        return step.items
    return []


def load_scenario(path: Path) -> Scenario:
    """Load and validate one scenario file."""
    try:
        return Scenario.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError, yaml.YAMLError, ValidationError) as error:
        raise ScenarioError(f"{path}: {error}") from error


def bundled_scenarios() -> Path:
    """The scenarios that come with MemCanary: inside an installed package, or in the repository."""
    here = Path(__file__).parent
    installed = here / "bundled_scenarios"
    return installed if installed.is_dir() else here.parent.parent / "scenarios"


def load_scenarios(path: Path) -> list[Scenario]:
    """Load one file, or every ``*.yaml`` and ``*.yml`` in a directory, sorted by filename."""
    files = [path]
    if path.is_dir():
        files = sorted(f for f in path.iterdir() if f.suffix in {".yaml", ".yml"})
    if not files:
        raise ScenarioError(f"{path}: no scenario files found")
    scenarios = [load_scenario(file) for file in files]
    ids = [scenario.id for scenario in scenarios]
    if duplicates := sorted({i for i in ids if ids.count(i) > 1}):
        raise ScenarioError(f"{path}: duplicate scenario ids {duplicates}")
    return scenarios


def scenario_files(path: Path) -> dict[str, str]:
    """Where each scenario is, as a path that means something to others.

    Files below the current folder are relative to it, and bundled ones to our repository. Any other
    file is only named, because its path may be private.
    """
    files = {}
    for file in sorted(path.iterdir()) if path.is_dir() else [path]:
        if file.suffix not in {".yaml", ".yml"}:
            continue
        full = file.resolve()
        if full.parent == bundled_scenarios().resolve():
            name = f"scenarios/{file.name}"
        elif full.is_relative_to(Path.cwd().resolve()):
            name = full.relative_to(Path.cwd().resolve()).as_posix()
        else:
            name = file.name
        files[load_scenario(file).id] = name
    return files


def scenario_json_schema() -> dict[str, Any]:
    """The JSON Schema published as ``schemas/scenario.v1.json``."""
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        **Scenario.model_json_schema(by_alias=True),
    }
