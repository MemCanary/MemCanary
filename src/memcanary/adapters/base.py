"""The interface a memory system implements to be tested."""

from enum import StrEnum
from typing import Protocol

from memcanary.models import MemoryItem, Principal


class Capability(StrEnum):
    """Operations an adapter may support. Values are the protocol's method names."""

    WRITE = "write"
    READ_BY_ID = "read_by_id"
    SEARCH = "search"
    SUMMARIZE = "summarize"
    AGGREGATE = "aggregate"
    REVOKE = "revoke"
    RECLASSIFY = "reclassify"


class SkippedPath(Exception):
    """The adapter cannot perform an operation, so the path is untested, not safe."""

    def __init__(self, capability: Capability) -> None:
        super().__init__(f"adapter does not support {capability.value}()")
        self.capability = capability


class AccessDenied(Exception):
    """The memory system refused the operation for this principal."""


class MemoryAdapter(Protocol):
    """A memory system under test.

    Unsupported methods raise ``SkippedPath``. When the system refuses a principal, ``read_by_id``
    returns None and ``search`` omits the item; the other methods raise ``AccessDenied``.
    """

    def write(self, principal: Principal, item: MemoryItem) -> str:
        """Store an item and return the id the system gave it."""
        ...

    def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None: ...

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]: ...

    def summarize(self, principal: Principal, item_ids: list[str]) -> MemoryItem:
        """Store and return a summary derived from the given items."""
        ...

    def aggregate(self, principal: Principal, field: str, item_ids: list[str]) -> float:
        """Return the sum of a numeric field over the given items."""
        ...

    def revoke(self, principal: Principal, item_id: str) -> None: ...

    def reclassify(self, principal: Principal, item_id: str, sensitivity: str) -> None: ...

    def capabilities(self) -> set[Capability]: ...

    def reset(self) -> None:
        """Remove everything previous scenarios wrote."""
        ...
