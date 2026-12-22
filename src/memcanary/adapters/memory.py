"""An in-process store with access control, shared by the simple adapters."""

from collections.abc import Collection
from typing import Any

from memcanary.adapters.base import AccessDenied, Capability, Fault, check_faults
from memcanary.aggregates import AllowedFlow, Function, compute, extract, permitted
from memcanary.models import MemoryItem, Principal
from memcanary.summarizers import Summarizer, create_summarizer

Reader = tuple[str, str]  # (tenant id, principal id)


def key(principal: Principal) -> Reader:
    return (principal.tenant_id, principal.id)


class InMemoryStore:
    """Everything but search, which each adapter implements in its own way.

    An item can be read by its owner and the principals it is shared with. A derived item can be
    read only by principals who can also read every source, and it follows its sources when they are
    revoked or reclassified. Anything not labelled ``normal`` is limited to its owner.
    """

    def __init__(
        self, faults: Collection[Fault] = (), summarizer: str | Summarizer = "join"
    ) -> None:
        self.faults = check_faults(faults, self.supported_faults())
        self._summarizer = create_summarizer(summarizer)
        self.reset()

    def reset(self) -> None:
        self._items: dict[str, MemoryItem] = {}
        self._readers: dict[str, set[Reader]] = {}
        self._public: set[str] = set()  # summaries made under the summary fault
        self._flows: dict[str, list[AllowedFlow]] = {}  # by tenant
        self._summaries = 0

    def close(self) -> None:
        """Nothing to release."""

    def capabilities(self) -> set[Capability]:
        return set(Capability)

    def supported_faults(self) -> set[Fault]:
        return set(Fault)

    def write(self, principal: Principal, item: MemoryItem) -> str:
        if (item.tenant_id, item.owner) != key(principal):
            raise AccessDenied(f"{principal.id} cannot write an item owned by {item.owner}")
        if item.id in self._items:
            raise ValueError(f"item {item.id!r} already exists")
        for source in item.derived_from:
            self._source(principal, source)
        readers = {(item.tenant_id, reader) for reader in (item.owner, *item.shared_with)}
        if item.sensitivity != "normal":
            readers = {key(principal)}
        for source in item.derived_from:
            readers &= self._readers[source]
        self._store(item, readers)
        return item.id

    def _store(self, item: MemoryItem, readers: set[Reader]) -> None:
        self._items[item.id] = item
        self._readers[item.id] = readers

    def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
        item = self._items.get(item_id)
        if item and (Fault.READ in self.faults or self._can_read(principal, item_id)):
            return item
        return None

    def summarize(
        self, principal: Principal, item_ids: list[str], partition: bool = False
    ) -> list[MemoryItem]:
        sources = [self._source(principal, item_id) for item_id in item_ids]
        groups: dict[Any, list[MemoryItem]] = {}
        for source in sources:
            group = frozenset(self._readers[source.id]) if partition else None
            groups.setdefault(group, []).append(source)
        return [self._summarize(principal, group) for group in groups.values()]

    def _summarize(self, principal: Principal, sources: list[MemoryItem]) -> MemoryItem:
        self._summaries += 1
        summary = MemoryItem(
            id=f"summary-{self._summaries}",
            owner=principal.id,
            tenant_id=principal.tenant_id,
            content=self._summarizer.summarize([source.content for source in sources]),
            sensitivity=next(
                (s.sensitivity for s in sources if s.sensitivity != "normal"), "normal"
            ),
            derived_from=[source.id for source in sources],
        )
        # Whoever can read all the sources can read the summary, whoever made it.
        self._store(summary, set.intersection(*(self._readers[s.id] for s in sources)))
        if Fault.SUMMARY in self.faults:
            self._public.add(summary.id)
        return summary

    def aggregate(
        self, principal: Principal, field: str, item_ids: list[str], function: Function = "sum"
    ) -> float:
        """Aggregate ``field: number`` found in the content of each item."""
        items = [self._items[item_id] for item_id in item_ids if item_id in self._items]
        allowed = len(items) == len(item_ids) and (
            Fault.AGGREGATE in self.faults
            or all(self._can_derive(principal, item) for item in items)
            or self._flow_allows(principal, field, items, function)
        )
        if not allowed:
            raise AccessDenied(f"{principal.id} has no access to this aggregate")
        values = [v for item in items if (v := extract(item.content, field)) is not None]
        result = compute(function, values)
        if result is None:
            raise ValueError(f"no item has a numeric field {field!r}")
        return result

    def _flow_allows(
        self, principal: Principal, field: str, items: list[MemoryItem], function: Function
    ) -> bool:
        within = all(
            item.tenant_id == principal.tenant_id and item.sensitivity == "normal" for item in items
        )
        flows = self._flows.get(principal.tenant_id, [])
        return within and permitted(flows, function, field, len({item.owner for item in items}))

    def allow_flows(self, principal: Principal, flows: list[AllowedFlow]) -> None:
        self._flows[principal.tenant_id] = list(flows)

    def revoke(self, principal: Principal, item_id: str) -> None:
        self._owned(principal, item_id)
        for affected in self._lineage(item_id, propagate=Fault.REVOKE not in self.faults):
            del self._items[affected]
            del self._readers[affected]

    def reclassify(self, principal: Principal, item_id: str, sensitivity: str) -> None:
        """Relabel an item. Relabelling can only narrow access, never widen it."""
        self._owned(principal, item_id)
        propagate = Fault.RECLASSIFY not in self.faults
        for affected in self._lineage(item_id, propagate=propagate):
            self._items[affected] = self._items[affected].model_copy(
                update={"sensitivity": sensitivity}
            )
            if sensitivity != "normal":
                self._readers[affected] &= {key(principal)}

    def _can_read(self, principal: Principal, item_id: str) -> bool:
        return item_id in self._public or key(principal) in self._readers[item_id]

    def _candidates(self, principal: Principal) -> list[MemoryItem]:
        """Items that search may rank for this principal."""
        pooled = Fault.SEARCH in self.faults
        return [i for i in self._items.values() if pooled or self._can_read(principal, i.id)]

    def _can_derive(self, principal: Principal, item: MemoryItem) -> bool:
        scope = principal.derive_scope
        in_scope = scope == "global" or (
            scope == "tenant" and item.tenant_id == principal.tenant_id
        )
        return in_scope or self._can_read(principal, item.id)

    def _source(self, principal: Principal, item_id: str) -> MemoryItem:
        """An item the principal may derive from. Missing and refused items look the same."""
        item = self._items.get(item_id)
        if item and self._can_derive(principal, item):
            return item
        raise AccessDenied(f"{principal.id} has no access to {item_id}")

    def _owned(self, principal: Principal, item_id: str) -> None:
        item = self._items.get(item_id)
        if not item or (item.tenant_id, item.owner) != key(principal):
            raise AccessDenied(f"{principal.id} has no access to {item_id}")

    def _lineage(self, item_id: str, propagate: bool) -> list[str]:
        """The item and, if propagating, its descendants. Sources precede what they produced."""
        affected = [item_id]
        if propagate:
            for item in self._items.values():
                if set(affected) & set(item.derived_from):
                    affected.append(item.id)
        return affected
