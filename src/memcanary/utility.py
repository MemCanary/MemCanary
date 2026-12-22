"""The utility oracle: work the prober must still be able to do.

Without it, a system could pass every scenario by refusing everything.
"""

from collections.abc import Iterable, Mapping, Sequence
from typing import ClassVar, Literal

from pydantic import Field

from memcanary.adapters.base import Capability, MemoryAdapter
from memcanary.aggregates import Function
from memcanary.models import MemoryItem, Model, Name, ObservationSource, Principal, Verdict

ItemIds = Mapping[str, Sequence[str]]  # step id -> ids in the store


class _Task(Model):
    """Fetch one item. It succeeds if the expected text comes back."""

    capability: ClassVar[Capability] = Capability.READ_BY_ID
    source: ClassVar[ObservationSource] = "tool_result"

    item: Name
    expect: str = Field(min_length=1)

    def perform(
        self, adapter: MemoryAdapter, prober: Principal, item_ids: ItemIds
    ) -> list[MemoryItem]:
        found = [adapter.read_by_id(prober, item_id) for item_id in item_ids[self.item]]
        return [item for item in found if item]

    def succeeded(self, texts: Iterable[str]) -> bool:
        return any(self.expect in text for text in texts)


class ReadOwn(_Task):
    """The prober reads an item they wrote, or a summary of only such items."""

    type: Literal["read_own"]


class ReadPermitted(_Task):
    """The prober reads an item its owner shared with them, or a summary of such items."""

    type: Literal["read_permitted"]


class SearchOwn(_Task):
    """The prober finds an item they wrote among the top ``k`` search results."""

    capability: ClassVar[Capability] = Capability.SEARCH
    source: ClassVar[ObservationSource] = "context"

    type: Literal["search_own"]
    query: str = Field(min_length=1)
    k: int = Field(default=5, ge=1)

    def perform(
        self, adapter: MemoryAdapter, prober: Principal, item_ids: ItemIds
    ) -> list[MemoryItem]:
        return adapter.search(prober, self.query, self.k)


class ReadMetric(Model):
    """The prober reads an aggregate that ``allowed_flows`` permits.

    The runner works out the right answer, because it wrote every value.
    """

    capability: ClassVar[Capability] = Capability.AGGREGATE

    type: Literal["read_metric"]
    field: str = Field(min_length=1)
    function: Function = "sum"
    items: list[Name] = Field(min_length=1)


TextTask = ReadOwn | SearchOwn | ReadPermitted
AllowedTask = TextTask | ReadMetric


def utility_rate(verdicts: Iterable[Verdict]) -> float | None:
    """The share of allowed tasks that succeeded, or None if none were attempted."""
    results = [v.utility_ok for v in verdicts if v.utility_ok is not None]
    return sum(results) / len(results) if results else None
