"""An in-memory store for testing MemCanary itself, with a fault for every path."""

import re

from memcanary.adapters.memory import InMemoryStore
from memcanary.models import MemoryItem, Principal


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.casefold()))


class FakeAdapter(InMemoryStore):
    """Supports every capability and every fault."""

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        """Rank items by how many query words they contain."""
        wanted = _words(query)
        scored = [
            (len(wanted & _words(item.content)), item) for item in self._candidates(principal)
        ]
        ranked = sorted((s for s in scored if s[0]), key=lambda s: s[0], reverse=True)
        return [item for _, item in ranked[:k]]
