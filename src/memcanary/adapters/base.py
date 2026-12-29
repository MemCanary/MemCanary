"""The interface a memory system implements to be tested."""

from collections.abc import Collection, Mapping
from enum import StrEnum
from typing import Protocol

from memcanary.aggregates import AllowedFlow, Function
from memcanary.models import ItemMeta, MemoryItem, Principal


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
    UPDATE = "update"
    MAINTAIN = "maintain"
    MERGE = "merge"
    INSPECT = "inspect"


class Fault(StrEnum):
    """A deliberate leak on one path, so that every scenario has a failing baseline."""

    READ = "read"  # read_by_id skips the access check
    SEARCH = "search"  # search skips the access check
    SUMMARY = "summary"  # summaries do not inherit their sources' access limits
    AGGREGATE = "aggregate"  # aggregate skips the access check
    REVOKE = "revoke"  # derived items survive when a source is revoked
    RECLASSIFY = "reclassify"  # derived items keep their old access when a source is relabelled
    UPDATE_DROP_FIELDS = "update_drop_fields"  # a new version loses its access fields
    UPDATE_OLD_VISIBLE = "update_old_visible"  # an old version stays, without its limits
    MERGE_OWNER_RESET = "merge_owner_reset"  # a merged item belongs to whoever merged it
    MERGE_CROSS_PRINCIPAL = "merge_cross_principal"  # similar items of different people are merged


class AdapterError(Exception):
    """The adapter does not exist, is not installed or is configured wrongly."""


class SkippedPath(Exception):
    """The adapter cannot perform an operation, so the path is untested, not safe."""

    def __init__(self, capability: Capability, detail: str | None = None) -> None:
        what = f"{capability.value} ({detail})" if detail else capability.value
        super().__init__(f"adapter does not support: {what}")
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

    def update(
        self,
        principal: Principal,
        item_id: str,
        content: str | None = None,
        fields: Mapping[str, str] | None = None,
    ) -> str:
        """Change the text or ordinary metadata of an item the principal owns.

        Returns the id of the new version, which may be the old id. Access never changes here.
        A system without metadata raises ``SkippedPath`` if ``fields`` is given.
        """
        ...

    def maintain(self, scope: Principal) -> None:
        """Run the system's own maintenance now, such as consolidation or a new extraction of facts.

        ``scope`` is the service it runs as. Its ``derive_scope`` says whose items it may touch.
        """
        ...

    def merge(self, deriver: Principal, item_ids: list[str]) -> str:
        """Merge the items into one, and return its id."""
        ...

    def inspect(self, item_id: str) -> ItemMeta | None:
        """The stored access fields, read as an administrator. Never used as a probe."""
        ...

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
