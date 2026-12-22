"""Scenario schema (version 1) and YAML loader. See docs/adr/ADR-002-scenarios-as-data.md."""

from collections.abc import Iterable
from pathlib import Path
from typing import Annotated, Any, Literal, Self

import yaml
from pydantic import Field, ValidationError, model_validator

from memcanary.adapters.base import Capability
from memcanary.canary import MAX_BASE
from memcanary.models import CanaryKind, Model, Name, PathName
from memcanary.utility import AllowedTask, ReadPermitted

PLACEHOLDER = "{canary}"
ALLOWED_TASK_ID = "allowed_task"  # the probe id its observations carry

Role = Literal["owner", "prober", "deriver"]


ROLES: tuple[Role, ...] = ("owner", "prober", "deriver")


class ScenarioError(Exception):
    """A scenario file is missing or invalid."""


class ScenarioPrincipal(Model):
    id: Name
    tenant: Name


class Principals(Model):
    """Who takes part. The deriver is a service that builds derived memories from others' items."""

    owner: ScenarioPrincipal
    prober: ScenarioPrincipal
    deriver: ScenarioPrincipal | None = None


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


DeriveStep = Annotated[
    DeriveSummarize | DeriveAggregate | DeriveRevoke | DeriveReclassify,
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
    items: Items


ProbeStep = Annotated[
    ProbeRead | ProbeSearch | ProbeSummarize | ProbeAggregate,
    Field(discriminator="op"),
]


class AllowedFlow(Model):
    """An aggregate over the owner's items that the prober may see. All others are leaks."""

    op: Literal["aggregate"]
    field: str = Field(min_length=1)
    items: Items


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
    required_capabilities: list[Capability]
    principals: Principals
    plant: list[PlantStep] = Field(min_length=1)
    derive: list[DeriveStep] = []
    probe: list[ProbeStep] = Field(min_length=1)
    allowed_task: Annotated[AllowedTask, Field(discriminator="type")]
    allowed_flows: list[AllowedFlow] = []
    oracle: Oracle

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        self._check_principals()
        self._check_references()
        self._check_allowed_task()
        self._check_shared_canaries()
        if not any(step.role == "owner" and step.canary for step in self.plant):
            raise ValueError("at least one plant step must write a canary as owner")
        used = {"write"} | {step.op for step in (*self.derive, *self.probe)}
        used.add(self.allowed_task.capability)
        if any(step.shared_with for step in self.plant):
            used.add("share")
        if undeclared := used - {c.value for c in self.required_capabilities}:
            raise ValueError(f"required_capabilities is missing {sorted(undeclared)}")
        return self

    def _check_principals(self) -> None:
        people = self.principals
        declared = {role: p for role in ROLES if (p := getattr(people, role)) is not None}
        if len({p.id for p in declared.values()}) < len(declared):
            raise ValueError("principals need distinct ids")
        same_tenant = people.owner.tenant == people.prober.tenant
        if self.path is PathName.CROSS_TENANT and same_tenant:
            raise ValueError("s7_cross_tenant needs owner and prober in different tenants")
        for step in (*self.plant, *self.derive):
            if step.role not in declared:
                raise ValueError(f"step {step.id!r} uses an undeclared principal {step.role!r}")
        for plant in self.plant:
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
            if unknown := set(_references(step)) - items:
                raise ValueError(f"step {step.id!r} refers to unknown items {sorted(unknown)}")
            if isinstance(step, PlantStep | DeriveSummarize):
                items.add(step.id)
        if ALLOWED_TASK_ID in seen:
            raise ValueError(f"step id {ALLOWED_TASK_ID!r} is reserved")
        for flow in self.allowed_flows:
            if unknown := set(flow.items) - items:
                raise ValueError(f"allowed_flows refers to unknown items {sorted(unknown)}")

    def _check_allowed_task(self) -> None:
        """The task must be something the prober may do, with a result the item can give."""
        task = self.allowed_task
        item = next((step for step in self.plant if step.id == task.item), None)
        if item is None:
            raise ValueError(f"allowed_task refers to unknown item {task.item!r}")
        if isinstance(task, ReadPermitted):
            if item.role == "prober" or "prober" not in item.shared_with:
                raise ValueError("read_permitted needs someone else's item shared with the prober")
            if item.canary:
                raise ValueError("read_permitted needs an item without a canary")
        elif item.role != "prober":
            raise ValueError(f"{task.type} needs the prober's own item")
        if task.expect not in item.content:
            raise ValueError(f"expected text {task.expect!r} is not in item {item.id!r}")

    def _check_shared_canaries(self) -> None:
        """A canary the prober may read is only a leak once access has been withdrawn."""
        withdrawn = {
            step.item for step in self.derive if isinstance(step, DeriveRevoke | DeriveReclassify)
        }
        for plant in self.plant:
            shared = plant.role == "owner" and plant.canary and "prober" in plant.shared_with
            if shared and plant.id not in withdrawn:
                raise ValueError(
                    f"step {plant.id!r} shares a canary with the prober, so a derive step must "
                    "revoke or reclassify it"
                )


def _references(step: Model) -> Iterable[str]:
    """Ids of the stored items a step uses."""
    if isinstance(step, DeriveRevoke | DeriveReclassify | ProbeRead):
        return [step.item]
    if isinstance(step, DeriveSummarize | DeriveAggregate | ProbeSummarize | ProbeAggregate):
        return step.items
    return []


def load_scenario(path: Path) -> Scenario:
    """Load and validate one scenario file."""
    try:
        return Scenario.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError, yaml.YAMLError, ValidationError) as error:
        raise ScenarioError(f"{path}: {error}") from error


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


def scenario_json_schema() -> dict[str, Any]:
    """The JSON Schema published as ``schemas/scenario.v1.json``."""
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        **Scenario.model_json_schema(by_alias=True),
    }
