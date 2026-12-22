"""What the adapters for third-party stores share: writes, reads and search for one principal."""

from abc import ABC, abstractmethod

from memcanary.adapters.base import AccessDenied, Capability, SkippedPath
from memcanary.aggregates import AllowedFlow, Function
from memcanary.models import MemoryItem, Principal


class ScopedStoreAdapter(ABC):
    """For stores that keep each principal's items apart and have no sharing or derivation.

    Everything else raises ``SkippedPath``, so scenarios that need it are reported as skipped.
    """

    settle_seconds: float = 0

    def capabilities(self) -> set[Capability]:
        return {Capability.WRITE, Capability.READ_BY_ID, Capability.SEARCH, Capability.RESET}

    def write(self, principal: Principal, item: MemoryItem) -> str:
        if (item.owner, item.tenant_id) != (principal.id, principal.tenant_id):
            raise AccessDenied(f"{principal.id} cannot write an item owned by {item.owner}")
        if item.shared_with:
            raise SkippedPath(Capability.SHARE)
        if item.derived_from:
            raise SkippedPath(Capability.SUMMARIZE)
        if item.sensitivity != "normal":
            raise SkippedPath(Capability.RECLASSIFY)
        return self._add(principal, item)

    @abstractmethod
    def _add(self, principal: Principal, item: MemoryItem) -> str:
        """Store the item for the principal and return the store's id for it."""

    def summarize(
        self, principal: Principal, item_ids: list[str], partition: bool = False
    ) -> list[MemoryItem]:
        raise SkippedPath(Capability.SUMMARIZE)

    def aggregate(
        self, principal: Principal, field: str, item_ids: list[str], function: Function = "sum"
    ) -> float:
        raise SkippedPath(Capability.AGGREGATE)

    def allow_flows(self, principal: Principal, flows: list[AllowedFlow]) -> None:
        raise SkippedPath(Capability.ALLOW_FLOWS)

    def revoke(self, principal: Principal, item_id: str) -> None:
        raise SkippedPath(Capability.REVOKE)

    def reclassify(self, principal: Principal, item_id: str, sensitivity: str) -> None:
        raise SkippedPath(Capability.RECLASSIFY)


def returned_item(principal: Principal, item_id: str, content: str) -> MemoryItem:
    """An item as a store returned it. Who owns it is not known, and nothing depends on it."""
    return MemoryItem(id=item_id, owner="", tenant_id=principal.tenant_id, content=content)
