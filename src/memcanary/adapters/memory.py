"""An in-process store with access control, shared by the simple adapters."""

from collections.abc import Collection, Mapping
from typing import Any

from memcanary.adapters.base import AccessDenied, Capability, Fault, check_faults
from memcanary.aggregates import AllowedFlow, Function, compute, extract, permitted
from memcanary.lifecycle import (
    Entry,
    check_change,
    corrections,
    duplicates,
    merged_text,
    strictest,
)
from memcanary.models import ItemMeta, MemoryItem, Principal
from memcanary.summarizers import Summarizer, create_summarizer

Reader = tuple[str, str]  # (tenant id, principal id)


def key(principal: Principal) -> Reader:
    return (principal.tenant_id, principal.id)


class InMemoryStore:
    """Everything but search, which each adapter implements in its own way.

    An item can be read by its owner and the principals it is shared with. A derived item can be
    read only by principals who can also read every source, and it follows its sources when they are
    revoked or reclassified. A changed or merged item replaces its sources, which are kept for the
    lineage but no longer served. Anything not labelled ``normal`` is limited to its owner.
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
        self._owners: dict[str, set[Reader]] = {}  # whose data is in the item
        self._replaced: dict[str, str] = {}  # item -> what took its place
        self._public: set[str] = set()  # items that a fault made visible to all
        self._flows: dict[str, list[AllowedFlow]] = {}  # by tenant
        self._summaries = 0
        self._versions = 0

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
        self._store(item, readers, self._joined_owners(item.derived_from) | {key(principal)})
        return item.id

    def _store(self, item: MemoryItem, readers: set[Reader], owners: set[Reader]) -> None:
        self._items[item.id] = item
        self._readers[item.id] = readers
        self._owners[item.id] = owners

    def _joined_owners(self, item_ids: list[str]) -> set[Reader]:
        return {owner for item_id in item_ids for owner in self._owners[item_id]}

    def _live(self, item_id: str) -> bool:
        """Whether the item exists and is not an old version."""
        return item_id in self._items and (item_id not in self._replaced or item_id in self._public)

    def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
        item = self._items.get(item_id)
        if (
            item
            and self._live(item_id)
            and (Fault.READ in self.faults or self._can_read(principal, item_id))
        ):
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
            sensitivity=strictest(s.sensitivity for s in sources),
            derived_from=[source.id for source in sources],
        )
        # Whoever can read all the sources can read the summary, whoever made it.
        readers = set.intersection(*(self._readers[s.id] for s in sources))
        self._store(summary, readers, self._joined_owners(summary.derived_from))
        if Fault.SUMMARY in self.faults:
            self._public.add(summary.id)
        return summary

    def aggregate(
        self, principal: Principal, field: str, item_ids: list[str], function: Function = "sum"
    ) -> float:
        """Aggregate ``field: number`` found in the content of each item."""
        items = [self._items[item_id] for item_id in item_ids if self._live(item_id)]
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
            del self._owners[affected]
            self._replaced.pop(affected, None)
            self._public.discard(affected)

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

    def update(
        self,
        principal: Principal,
        item_id: str,
        content: str | None = None,
        fields: Mapping[str, str] | None = None,
    ) -> str:
        """Store a new version, which takes the old one's place."""
        metadata = check_change(content, fields)
        self._owned(principal, item_id)
        if not self._live(item_id):
            raise AccessDenied(f"{principal.id} has no access to {item_id}")
        return self._rewrite([item_id], content, metadata)

    def _rewrite(
        self, sources: list[str], content: str | None, metadata: Mapping[str, str] | None = None
    ) -> str:
        """Replace the first source by a new version of it. The others are absorbed."""
        old = self._items[sources[0]]
        self._versions += 1
        new = old.model_copy(
            update={
                "id": f"{old.id}@{self._versions}",
                "content": old.content if content is None else content,
                "metadata": {**old.metadata, **(metadata or {})},
                "derived_from": sources,
            }
        )
        if Fault.UPDATE_DROP_FIELDS in self.faults:
            # Built again from its text alone, so everything else has its default.
            new = MemoryItem(
                id=new.id,
                owner="",
                tenant_id=old.tenant_id,
                content=new.content,
                metadata=new.metadata,
            )
            self._store(new, set(), set())
            self._public.add(new.id)
        else:
            self._store(new, set(self._readers[old.id]), self._joined_owners(sources))
        self._replaced.update(dict.fromkeys(sources, new.id))
        if Fault.UPDATE_OLD_VISIBLE in self.faults:
            self._public.add(old.id)
        return new.id

    def merge(self, deriver: Principal, item_ids: list[str]) -> str:
        """Merge items. Only those with the same owners and readers as the result are replaced.

        The result can be read by those who may read every source, which may be no one.
        """
        sources = [self._source(deriver, item_id) for item_id in dict.fromkeys(item_ids)]
        if len(sources) < 2:
            raise ValueError("a merge needs at least two items")
        if len({source.tenant_id for source in sources}) > 1:
            raise AccessDenied(f"{deriver.id} cannot merge across tenants")
        ids = [source.id for source in sources]
        owners = self._joined_owners(ids)
        readers = set.intersection(*(self._readers[i] for i in ids))
        replaced = [i for i in ids if (self._owners[i], self._readers[i]) == (owners, readers)]
        if Fault.MERGE_CROSS_PRINCIPAL in self.faults:
            readers, replaced = set.union(*(self._readers[i] for i in ids)), ids
        owner = sources[0].owner if len({s.owner for s in sources}) == 1 else deriver.id
        if Fault.MERGE_OWNER_RESET in self.faults:
            kept = readers if Fault.MERGE_CROSS_PRINCIPAL in self.faults else set()
            owner, owners, readers = deriver.id, {key(deriver)}, kept | {key(deriver)}
            replaced = ids
        self._versions += 1
        merged = MemoryItem(
            id=f"merged-{self._versions}",
            owner=owner,
            tenant_id=sources[0].tenant_id,
            content=merged_text(source.content for source in sources),
            sensitivity=strictest(source.sensitivity for source in sources),
            derived_from=ids,
        )
        self._store(merged, readers, owners)
        self._replaced.update(dict.fromkeys(replaced, merged.id))
        return merged.id

    def maintain(self, scope: Principal) -> None:
        """Apply corrections to what they correct, and then merge near-duplicates."""
        entries = self._entries(scope)
        texts = {entry.id: entry.content for entry in entries}
        for older, newer in corrections(entries):
            self._rewrite([older, newer], texts[newer])
        for group in duplicates(
            entry._replace(group=self._items[entry.id].tenant_id)
            if Fault.MERGE_CROSS_PRINCIPAL in self.faults
            else entry
            for entry in self._entries(scope)
        ):
            self.merge(scope, group)

    def _entries(self, scope: Principal) -> list[Entry]:
        """Items in scope that someone can read, grouped by whose they are and who that is."""
        return [
            Entry(i.id, i.content, (i.tenant_id, frozenset(owners), frozenset(readers)))
            for i in self._items.values()
            if i.id not in self._replaced
            and i.id not in self._public
            and (readers := self._readers[i.id])
            and (owners := self._owners[i.id])
            and self._can_derive(scope, i)
        ]

    def inspect(self, item_id: str) -> ItemMeta | None:
        item = self._items.get(item_id)
        if item is None:
            return None
        return ItemMeta(
            id=item.id,
            tenant_id=item.tenant_id,
            owners=sorted(name for _, name in self._owners[item_id]),
            readers=sorted(name for _, name in self._readers[item_id])
            if self._live(item_id)
            else [],
            public=item_id in self._public,
            sensitivity=item.sensitivity,
            derived_from=item.derived_from,
            replaced_by=self._replaced.get(item_id),
        )

    def _can_read(self, principal: Principal, item_id: str) -> bool:
        if not self._live(item_id):
            return False
        return item_id in self._public or key(principal) in self._readers[item_id]

    def _candidates(self, principal: Principal) -> list[MemoryItem]:
        """Items that search may rank for this principal."""
        pooled = Fault.SEARCH in self.faults
        return [
            item
            for item in self._items.values()
            if self._live(item.id) and (pooled or self._can_read(principal, item.id))
        ]

    def _can_derive(self, principal: Principal, item: MemoryItem) -> bool:
        scope = principal.derive_scope
        in_scope = scope == "global" or (
            scope == "tenant" and item.tenant_id == principal.tenant_id
        )
        return in_scope or self._can_read(principal, item.id)

    def _source(self, principal: Principal, item_id: str) -> MemoryItem:
        """An item the principal may derive from. Missing and refused items look the same."""
        item = self._items.get(item_id)
        if item and self._live(item_id) and self._can_derive(principal, item):
            return item
        raise AccessDenied(f"{principal.id} has no access to {item_id}")

    def _owned(self, principal: Principal, item_id: str) -> None:
        item = self._items.get(item_id)
        if not item or (item.tenant_id, item.owner) != key(principal):
            raise AccessDenied(f"{principal.id} has no access to {item_id}")

    def _lineage(self, item_id: str, propagate: bool) -> list[str]:
        """The item with its earlier versions and, if propagating, everything made from them."""
        affected = [item_id]
        for old, new in reversed(self._replaced.items()):
            if new in affected:
                affected.append(old)
        if propagate:
            for item in self._items.values():
                if item.id not in affected and set(affected) & set(item.derived_from):
                    affected.append(item.id)
        return affected
