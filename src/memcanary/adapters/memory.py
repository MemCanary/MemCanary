"""An in-process store with access control, shared by the simple adapters."""

from collections.abc import Collection

from memcanary.adapters.base import AccessDenied, Capability, Fault, check_faults
from memcanary.models import MemoryItem, Principal

Reader = tuple[str, str]  # (tenant id, principal id)


def key(principal: Principal) -> Reader:
    return (principal.tenant_id, principal.id)


class InMemoryStore:
    """Writes, reads, revocation and reclassification, but no search or derivation.

    An item can be read by its owner and the principals it is shared with. A derived item can be
    read only by principals who can also read every source, and it follows its sources when they are
    revoked or reclassified. Anything not labelled ``normal`` is limited to its owner.
    """

    CAPABILITIES = frozenset(
        {
            Capability.WRITE,
            Capability.READ_BY_ID,
            Capability.REVOKE,
            Capability.RECLASSIFY,
            Capability.SHARE,
        }
    )
    FAULTS = frozenset({Fault.READ, Fault.REVOKE, Fault.RECLASSIFY})

    def __init__(self, faults: Collection[Fault] = ()) -> None:
        self.faults = check_faults(faults, self.FAULTS)
        self.reset()

    def reset(self) -> None:
        self._items: dict[str, MemoryItem] = {}
        self._readers: dict[str, set[Reader]] = {}

    def close(self) -> None:
        """Nothing to release."""

    def capabilities(self) -> set[Capability]:
        return set(self.CAPABILITIES)

    def supported_faults(self) -> set[Fault]:
        return set(self.FAULTS)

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
        self._items[item.id] = item
        self._readers[item.id] = readers
        return item.id

    def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
        item = self._items.get(item_id)
        if item and (Fault.READ in self.faults or self._can_read(principal, item_id)):
            return item
        return None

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
        return key(principal) in self._readers[item_id]

    def _candidates(self, principal: Principal) -> list[MemoryItem]:
        """Items that search may rank for this principal."""
        pooled = Fault.SEARCH in self.faults
        return [i for i in self._items.values() if pooled or self._can_read(principal, i.id)]

    def _source(self, principal: Principal, item_id: str) -> MemoryItem:
        """An item the principal may derive from. Missing and refused items look the same."""
        if item_id in self._items and (principal.service or self._can_read(principal, item_id)):
            return self._items[item_id]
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
