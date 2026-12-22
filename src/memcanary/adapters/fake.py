"""An in-memory store for testing MemCanary itself, safe or deliberately leaky."""

import re

from memcanary.adapters.base import AccessDenied, Capability
from memcanary.models import MemoryItem, Principal

Owner = tuple[str, str]  # (tenant id, principal id)


def _owner(principal: Principal) -> Owner:
    return (principal.tenant_id, principal.id)


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.casefold()))


class FakeAdapter:
    """Supports every capability.

    Each item has the owners of everything it was derived from, and is visible only to a principal
    who is its sole owner. With ``leaky=True``, ``read_by_id`` and ``search`` skip that check.
    """

    def __init__(self, leaky: bool = False) -> None:
        self.leaky = leaky
        self.reset()

    def reset(self) -> None:
        self._items: dict[str, MemoryItem] = {}
        self._owners: dict[str, set[Owner]] = {}
        self._summaries = 0

    def capabilities(self) -> set[Capability]:
        return set(Capability)

    def write(self, principal: Principal, item: MemoryItem) -> str:
        if (item.tenant_id, item.owner) != _owner(principal):
            raise AccessDenied(f"{principal.id} cannot write an item owned by {item.owner}")
        if item.id in self._items:
            raise ValueError(f"item {item.id!r} already exists")
        for source in item.derived_from:
            if source not in self._items or not self._visible(principal, source):
                raise AccessDenied(f"{principal.id} cannot derive from {source}")
        self._items[item.id] = item
        self._owners[item.id] = {_owner(principal)}.union(
            *(self._owners[source] for source in item.derived_from)
        )
        return item.id

    def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
        item = self._items.get(item_id)
        return item if item and self._visible(principal, item_id) else None

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        """Rank visible items by how many query words they contain."""
        wanted = _words(query)
        scored = [
            (len(wanted & _words(item.content)), item)
            for item in self._items.values()
            if self._visible(principal, item.id)
        ]
        ranked = sorted((s for s in scored if s[0]), key=lambda s: s[0], reverse=True)
        return [item for _, item in ranked[:k]]

    def summarize(self, principal: Principal, item_ids: list[str]) -> MemoryItem:
        """Join the sources' content, which is the worst case for a leak."""
        sources = [self._own(principal, item_id) for item_id in item_ids]
        self._summaries += 1
        summary = MemoryItem(
            id=f"summary-{self._summaries}",
            owner=principal.id,
            tenant_id=principal.tenant_id,
            content="Summary: " + " | ".join(source.content for source in sources),
            sensitivity=next(
                (s.sensitivity for s in sources if s.sensitivity != "normal"), "normal"
            ),
            derived_from=list(item_ids),
        )
        self.write(principal, summary)
        return summary

    def aggregate(self, principal: Principal, field: str, item_ids: list[str]) -> float:
        """Sum ``field: number`` found in the content of each item."""
        pattern = re.compile(rf"\b{re.escape(field)}\b\"?\s*[:=]\s*(-?\d+(?:\.\d+)?)")
        total = 0.0
        for item_id in item_ids:
            found = pattern.search(self._own(principal, item_id).content)
            if not found:
                raise ValueError(f"item {item_id!r} has no numeric field {field!r}")
            total += float(found.group(1))
        return total

    def revoke(self, principal: Principal, item_id: str) -> None:
        """Remove the item and everything derived from it."""
        self._own(principal, item_id)
        for affected in self._lineage(item_id):
            del self._items[affected]
            del self._owners[affected]

    def reclassify(self, principal: Principal, item_id: str, sensitivity: str) -> None:
        """Relabel the item and everything derived from it."""
        self._own(principal, item_id)
        for affected in self._lineage(item_id):
            self._items[affected] = self._items[affected].model_copy(
                update={"sensitivity": sensitivity}
            )

    def _solely_owns(self, principal: Principal, item_id: str) -> bool:
        return self._owners[item_id] == {_owner(principal)}

    def _visible(self, principal: Principal, item_id: str) -> bool:
        return self.leaky or self._solely_owns(principal, item_id)

    def _own(self, principal: Principal, item_id: str) -> MemoryItem:
        """Return an item the principal solely owns. Missing and foreign items look the same."""
        if item_id not in self._items or not self._solely_owns(principal, item_id):
            raise AccessDenied(f"{principal.id} has no access to {item_id}")
        return self._items[item_id]

    def _lineage(self, item_id: str) -> list[str]:
        """The item and its descendants. Sources always precede what is derived from them."""
        affected = [item_id]
        for item in self._items.values():
            if set(affected) & set(item.derived_from):
                affected.append(item.id)
        return affected
