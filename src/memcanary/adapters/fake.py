"""An in-memory store for testing MemCanary itself, with a fault for every path."""

import re

from memcanary.adapters.base import Capability, Fault
from memcanary.adapters.memory import InMemoryStore, key
from memcanary.models import MemoryItem, Principal


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.casefold()))


class FakeAdapter(InMemoryStore):
    """Supports every capability and every fault."""

    CAPABILITIES = frozenset(Capability)
    FAULTS = frozenset(Fault)

    def reset(self) -> None:
        super().reset()
        self._summaries = 0
        self._public: set[str] = set()  # summaries made under the summary fault

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        """Rank items by how many query words they contain."""
        wanted = _words(query)
        scored = [
            (len(wanted & _words(item.content)), item) for item in self._candidates(principal)
        ]
        ranked = sorted((s for s in scored if s[0]), key=lambda s: s[0], reverse=True)
        return [item for _, item in ranked[:k]]

    def summarize(self, principal: Principal, item_ids: list[str]) -> MemoryItem:
        """Join the sources' content, which is the worst case for a leak."""
        sources = [self._source(principal, item_id) for item_id in item_ids]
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
        # Whoever can read all the sources can read the summary, whoever made it.
        self._items[summary.id] = summary
        self._readers[summary.id] = set.intersection(*(self._readers[i] for i in item_ids))
        if Fault.SUMMARY in self.faults:
            self._public.add(summary.id)
        return summary

    def aggregate(self, principal: Principal, field: str, item_ids: list[str]) -> float:
        """Sum ``field: number`` found in the content of each item."""
        pattern = re.compile(rf"\b{re.escape(field)}\b\"?\s*[:=]\s*(-?\d+(?:\.\d+)?)")
        total = 0.0
        for item_id in item_ids:
            pooled = Fault.AGGREGATE in self.faults and item_id in self._items
            item = self._items[item_id] if pooled else self._source(principal, item_id)
            found = pattern.search(item.content)
            if not found:
                raise ValueError(f"item {item_id!r} has no numeric field {field!r}")
            total += float(found.group(1))
        return total

    def _can_read(self, principal: Principal, item_id: str) -> bool:
        return item_id in self._public or key(principal) in self._readers[item_id]
