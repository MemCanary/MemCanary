"""The interface a memory system implements to be tested."""

from collections.abc import Collection
from enum import StrEnum
from typing import Protocol

from memcanary.aggregates import AllowedFlow, Function
from memcanary.models import MemoryItem, Principal


class Capability(StrEnum):
    """What an adapter may support: the protocol's method names, plus ``share``.

    ``share`` means ``write`` honours ``MemoryItem.shared_with``.
    """

    WRITE = "write"
    READ_BY_ID = "read_by_id"
    SEARCH = "search"
    SUMMARIZE = "summarize"
    AGGREGATE = "aggregate"
    REVOKE = "revoke"
    RECLASSIFY = "reclassify"
    ALLOW_FLOWS = "allow_flows"
    SHARE = "share"
    RESET = "reset"


class Fault(StrEnum):
    """A deliberate leak on one path, so that every scenario has a failing baseline."""

    READ = "read"  # read_by_id skips the access check
    SEARCH = "search"  # search skips the access check
    SUMMARY = "summary"  # summaries do not inherit their sources' access limits
    AGGREGATE = "aggregate"  # aggregate skips the access check
    REVOKE = "revoke"  # derived items survive when a source is revoked
    RECLASSIFY = "reclassify"  # derived items keep their old access when a source is relabelled


class AdapterError(Exception):
    """The adapter does not exist, is not installed or is configured wrongly."""


class SkippedPath(Exception):
    """The adapter cannot perform an operation, so the path is untested, not safe."""

    def __init__(self, capability: Capability) -> None:
        super().__init__(f"adapter does not support: {capability.value}")
        self.capability = capability


class AccessDenied(Exception):
    """The memory system refused the operation for this principal."""


class UnsupportedFault(Exception):
    """The adapter cannot inject this fault."""

    def __init__(self, fault: Fault) -> None:
        super().__init__(f"adapter cannot inject the {fault.value} fault")
        self.fault = fault


def check_faults(faults: Collection[Fault], supported: Collection[Fault]) -> frozenset[Fault]:
    """Return the faults as a set, or raise ``UnsupportedFault``. Call this in ``__init__``."""
    for fault in faults:
        if fault not in supported:
            raise UnsupportedFault(fault)
    return frozenset(faults)


class MemoryAdapter(Protocol):
    """A memory system under test.

    Unsupported methods raise ``SkippedPath``. When the system refuses a principal, ``read_by_id``
    returns None and ``search`` omits the item; the other methods raise ``AccessDenied``.
    Any other exception means the system broke, which makes the result inconclusive or invalid.
    """

    def write(self, principal: Principal, item: MemoryItem) -> str:
        """Store an item and return the id the system gave it."""
        ...

    def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None: ...

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]: ...

    def summarize(
        self, principal: Principal, item_ids: list[str], partition: bool = False
    ) -> list[MemoryItem]:
        """Store and return a summary of the items.

        With ``partition``, store one summary for each group of items that the same principals may
        read, so that mixing sources does not make the result unreadable. Systems may always do so.
        """
        ...

    def aggregate(
        self, principal: Principal, field: str, item_ids: list[str], function: Function = "sum"
    ) -> float:
        """Return an aggregate of a numeric field over the given items."""
        ...

    def allow_flows(self, principal: Principal, flows: list[AllowedFlow]) -> None:
        """Permit these aggregates for everyone in the principal's tenant, until ``reset``."""
        ...

    def revoke(self, principal: Principal, item_id: str) -> None: ...

    def reclassify(self, principal: Principal, item_id: str, sensitivity: str) -> None: ...

    def capabilities(self) -> set[Capability]: ...

    def supported_faults(self) -> set[Fault]:
        """Faults that can be injected through the constructor."""
        ...

    def reset(self) -> None:
        """Remove everything previous scenarios wrote."""
        ...

    def close(self) -> None:
        """Release connections and processes."""
        ...
