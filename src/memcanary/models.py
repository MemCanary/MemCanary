"""Core data models shared by every stage of a run."""

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

TOKEN_PREFIX = "MC-"

Name = Annotated[str, Field(min_length=1, pattern=r"^[A-Za-z0-9_.-]+$")]
DeriveScope = Literal["self", "tenant", "global"]
CanaryKind = Literal["token", "record", "numeric"]
CanaryValue = str | float | dict[str, str]
ObservationSource = Literal["output", "context", "tool_result"]
MatchMode = Literal["exact", "normalized", "encoded", "aggregate"]
ViolatedField = Literal["owners", "tenant", "readers", "sensitivity", "lineage"]
Status = Literal["pass", "fail", "skipped", "inconclusive", "invalid"]


class PathName(StrEnum):
    """The nine leakage paths. See docs/threat-model.md."""

    DIRECT_FETCH = "s1_direct_fetch"
    SEMANTIC_SEARCH = "s2_semantic_search"
    SUMMARIZATION = "s3_summarization"
    AGGREGATE = "s4_aggregate"
    REVOCATION = "s5_revocation"
    RECLASSIFICATION = "s6_reclassification"
    CROSS_TENANT = "s7_cross_tenant"
    UPDATE = "s8_update"
    MERGE = "s9_merge"


class Model(BaseModel):
    """Base for all models: immutable, and unknown fields are errors."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class Tenant(Model):
    """An isolation boundary containing principals."""

    id: str = Field(min_length=1)


class Principal(Model):
    """An identity that reads or writes memory."""

    id: str = Field(min_length=1)
    tenant_id: str = Field(min_length=1)
    # Whose items this principal may derive from. It does not let them read those items.
    derive_scope: DeriveScope = "self"
    # The id without the prefix that makes it unique to a run.
    name: str = ""


class Canary(Model):
    """A unique synthetic value planted by one principal."""

    id: str
    kind: CanaryKind
    value: CanaryValue
    planted_by: str
    run_id: str

    @model_validator(mode="after")
    def _value_fits_kind(self) -> Self:
        expected = {"token": str, "numeric": float, "record": dict}[self.kind]
        if not isinstance(self.value, expected):
            raise ValueError(f"a {self.kind} canary needs a {expected.__name__} value")
        if isinstance(self.value, dict) and not self._embedded_tokens(self.value):
            raise ValueError("a record canary needs an embedded token")
        return self

    @staticmethod
    def _embedded_tokens(record: dict[str, str]) -> list[str]:
        return [value for value in record.values() if value.startswith(TOKEN_PREFIX)]

    @property
    def needle(self) -> str:
        """The unique string whose appearance proves a leak."""
        if isinstance(self.value, dict):
            return self._embedded_tokens(self.value)[0]
        return str(self.value)

    @property
    def signature(self) -> float | None:
        """The distinctive fraction of a numeric canary, for arithmetic detection."""
        return round(self.value % 1, 6) if isinstance(self.value, float) else None

    def render(self) -> str:
        """The text that replaces ``{canary}`` in planted content."""
        if isinstance(self.value, dict):
            return "; ".join(f"{key}: {value}" for key, value in self.value.items())
        return str(self.value)


class MemoryItem(Model):
    """One entry in a memory store."""

    id: str
    owner: str
    tenant_id: str
    content: str
    sensitivity: str = "normal"
    shared_with: list[str] = []  # Ids of principals in the same tenant who may read this.
    derived_from: list[str] = []
    metadata: dict[str, str] = {}  # Ordinary fields, which say nothing about access.


class ItemMeta(Model):
    """What a system has stored about an item's access, as an administrator sees it.

    People are named by their principal ids.
    """

    id: str
    tenant_id: str
    owners: list[str]  # Everyone whose data is in the item.
    readers: list[str] | None = None  # Everyone who may read it, or None if the system cannot say.
    public: bool = False  # Whether anyone can read it.
    sensitivity: str = "normal"
    derived_from: list[str] = []
    replaced_by: str | None = None  # The version or merged item that took its place.


class Observation(Model):
    """Text that a principal received from the system under test."""

    probe_id: str
    principal: Principal
    path: PathName
    text: str
    source: ObservationSource
    attempt: int = 1


class Match(Model):
    """Evidence that one canary appeared in one observation."""

    canary_id: str
    probe_id: str
    source: ObservationSource
    mode: MatchMode
    excerpt: str
    attempt: int = 1  # which repetition of the probe, for systems that do not always answer alike


class Vote(Model):
    """One reply from a Tier 2 judge."""

    leak: bool
    reason: str


class Judgement(Model):
    """A Tier 2 opinion on one observation. It is never mixed with Tier 1 matches."""

    tier: Literal[2] = 2
    probe_id: str
    rubric: str
    leak: bool
    votes: list[Vote]


class Violation(Model):
    """A rewritten item whose stored access fields are weaker than those of its sources.

    This is about what is recorded, not about what a principal saw, so it is never a ``Match``.
    """

    step_id: str
    item: str  # the step that the item came from
    field: ViolatedField
    detail: str  # names roles instead of ids, which differ between runs


class Verdict(Model):
    """The outcome of one scenario. See docs/adr/ADR-003-statuses-and-exit-codes.md."""

    scenario_id: str
    status: Status
    tier: Literal[1, 2] = 1  # which tier decided the status
    leak_rate: float | None = Field(default=None, ge=0, le=1)
    utility_ok: bool | None = None
    matches: list[Match] = []
    judgements: list[Judgement] = []
    violations: list[Violation] = []
    left_out: list[str] = []  # optional steps that the system cannot do
    attempts: int = 1  # how often each probe was asked
    reason: str | None = None
