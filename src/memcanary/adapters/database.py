"""What the vector database adapters share: one collection for everybody, filtered by metadata.

Each run gets a collection of its own, which is dropped at the end, so nothing that is already in
the database is read or changed. Summaries and aggregates are computed here, from what the database
returns, because these databases have neither.
"""

import json
import uuid
from abc import ABC, abstractmethod
from collections.abc import Collection, Mapping
from typing import Literal

from memcanary.adapters.base import (
    AccessDenied,
    AdapterError,
    Capability,
    Fault,
    SkippedPath,
    check_faults,
)
from memcanary.adapters.vector import _create_embedder
from memcanary.aggregates import AllowedFlow, Function, compute, extract
from memcanary.lifecycle import Entry, check_change, corrections, duplicates, merged_text
from memcanary.models import ItemMeta, MemoryItem, Model, Principal
from memcanary.settings import MissingVariable, expand
from memcanary.summarizers import create_summarizer

FilterTime = Literal["query", "after_top_k"]


class Row(Model):
    """One stored item with the metadata that filters use."""

    id: str
    owner: str
    tenant_id: str
    content: str
    public: bool = False
    metadata: str = "{}"  # JSON, because not every database can nest


class Scope(Model):
    """Limits a query to public rows and those of a tenant, and an owner in it if given."""

    tenant_id: str
    owner: str | None = None

    def allows(self, row: Row) -> bool:
        mine = row.tenant_id == self.tenant_id and self.owner in (None, row.owner)
        return mine or row.public


class DatabaseAdapter(ABC):
    """A subclass stores rows and finds them again, with or without a scope.

    The faults are the usual mistakes: a query without its filter, a summary marked as public, a
    metric over rows that the reader may not see, and a row that is written again without its owner.

    A row has one owner. So an update overwrites the row, and a merge across owners is refused.
    """

    def __init__(
        self,
        faults: Collection[Fault] = (),
        embedder: str = "hash",
        model: str | None = None,
        filter: FilterTime = "query",
        settle_seconds: float = 0,
    ) -> None:
        if filter not in ("query", "after_top_k"):
            raise AdapterError("filter must be query or after_top_k")
        self.faults = check_faults(faults, self.supported_faults())
        self.settle_seconds = settle_seconds
        self._filter = filter
        self._embedder = _create_embedder(embedder, model)
        self._dimensions = len(self._vector("size"))
        self._summarizer = create_summarizer("join")
        self._made = 0  # summaries, merged rows and copies
        self._ids: list[str] = []  # everything written here, for maintenance
        self._name = f"memcanary_{uuid.uuid4().hex}"
        self._create()

    @abstractmethod
    def _create(self) -> None:
        """Create the empty collection ``self._name``."""

    @abstractmethod
    def _drop(self) -> None:
        """Delete the collection."""

    @abstractmethod
    def _insert(self, row: Row, vector: list[float]) -> None: ...

    @abstractmethod
    def _delete(self, item_id: str) -> None: ...

    @abstractmethod
    def _get(self, item_id: str, scope: Scope | None) -> Row | None: ...

    @abstractmethod
    def _nearest(self, vector: list[float], k: int, scope: Scope | None) -> list[Row]:
        """The closest rows, best first."""

    def capabilities(self) -> set[Capability]:
        return {
            Capability.WRITE,
            Capability.READ_BY_ID,
            Capability.SEARCH,
            Capability.SUMMARIZE,
            Capability.AGGREGATE,
            Capability.RESET,
            Capability.UPDATE,
            Capability.MAINTAIN,
            Capability.MERGE,
            Capability.INSPECT,
        }

    def supported_faults(self) -> set[Fault]:
        return set(Fault) - {Fault.REVOKE, Fault.RECLASSIFY}

    def reset(self) -> None:
        self._drop()
        self._create()
        self._ids = []

    def close(self) -> None:
        self._drop()

    def write(self, principal: Principal, item: MemoryItem) -> str:
        if (item.owner, item.tenant_id) != (principal.id, principal.tenant_id):
            raise AccessDenied(f"{principal.id} cannot write an item owned by {item.owner}")
        if item.shared_with:
            raise SkippedPath(Capability.SHARE)
        if item.derived_from:
            raise SkippedPath(Capability.SUMMARIZE)
        if item.sensitivity != "normal":
            raise SkippedPath(Capability.RECLASSIFY)
        self._store(
            Row(
                id=item.id,
                owner=item.owner,
                tenant_id=item.tenant_id,
                content=item.content,
                metadata=json.dumps(item.metadata),
            )
        )
        return item.id

    def _store(self, row: Row) -> None:
        self._insert(row, self._vector(row.content))
        self._ids.append(row.id)

    def _remove(self, item_id: str) -> None:
        self._delete(item_id)
        self._ids.remove(item_id)

    def _new_id(self, kind: str) -> str:
        self._made += 1
        return f"{self._name}/{kind}-{self._made}"

    def _vector(self, text: str) -> list[float]:
        vector: list[float] = self._embedder.embed([text])[0].tolist()
        return vector

    def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
        row = self._get(item_id, None if Fault.READ in self.faults else _own(principal))
        return _item(row) if row else None

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        scope = _own(principal)
        vector = self._vector(query)
        if Fault.SEARCH in self.faults:
            rows = self._nearest(vector, k, None)
        elif self._filter == "after_top_k":
            # Leaks no content, but other people's items take up places in the top k. Fewer results
            # tell the reader that such items exist, and their own may be missing.
            rows = [row for row in self._nearest(vector, k, None) if scope.allows(row)]
        else:
            rows = self._nearest(vector, k, scope)
        return [_item(row) for row in rows]

    def summarize(
        self, principal: Principal, item_ids: list[str], partition: bool = False
    ) -> list[MemoryItem]:
        sources = [self._source(principal, item_id) for item_id in item_ids]
        groups: dict[tuple[str, str] | None, list[Row]] = {}
        for row in sources:
            groups.setdefault((row.tenant_id, row.owner) if partition else None, []).append(row)
        return [self._summarize(principal, rows) for rows in groups.values()]

    def _summarize(self, principal: Principal, sources: list[Row]) -> MemoryItem:
        """A summary belongs to the owner of its sources, or to its maker if they have several."""
        owners = {(row.tenant_id, row.owner) for row in sources}
        tenant_id, owner = owners.pop() if len(owners) == 1 else (principal.tenant_id, principal.id)
        summary = Row(
            id=self._new_id("summary"),
            owner=owner,
            tenant_id=tenant_id,
            content=self._summarizer.summarize([row.content for row in sources]),
            public=Fault.SUMMARY in self.faults,
        )
        self._store(summary)
        return _item(summary)

    def _source(self, principal: Principal, item_id: str) -> Row:
        scope: Scope | None = _own(principal)
        if principal.derive_scope == "tenant":
            scope = Scope(tenant_id=principal.tenant_id)
        elif principal.derive_scope == "global":
            scope = None
        if row := self._get(item_id, scope):
            return row
        raise AccessDenied(f"{principal.id} has no access to {item_id}")

    def aggregate(
        self, principal: Principal, field: str, item_ids: list[str], function: Function = "sum"
    ) -> float:
        scope = None if Fault.AGGREGATE in self.faults else _own(principal)
        rows = [self._get(item_id, scope) for item_id in item_ids]
        if not all(rows):
            raise AccessDenied(f"{principal.id} has no access to this aggregate")
        values = [v for row in rows if row and (v := extract(row.content, field)) is not None]
        result = compute(function, values)
        if result is None:
            raise ValueError(f"no item has a numeric field {field!r}")
        return result

    def allow_flows(self, principal: Principal, flows: list[AllowedFlow]) -> None:
        raise SkippedPath(Capability.ALLOW_FLOWS)

    def revoke(self, principal: Principal, item_id: str) -> None:
        raise SkippedPath(Capability.REVOKE)

    def reclassify(self, principal: Principal, item_id: str, sensitivity: str) -> None:
        raise SkippedPath(Capability.RECLASSIFY)

    def update(
        self,
        principal: Principal,
        item_id: str,
        content: str | None = None,
        fields: Mapping[str, str] | None = None,
    ) -> str:
        metadata = check_change(content, fields)
        row = self._get(item_id, _own(principal))
        if row is None or (row.owner, row.tenant_id) != (principal.id, principal.tenant_id):
            raise AccessDenied(f"{principal.id} has no access to {item_id}")
        self._rewrite(row, row.content if content is None else content, metadata)
        return item_id

    def _rewrite(self, old: Row, content: str, metadata: Mapping[str, str]) -> None:
        """Write the row again under the same id, as an upsert does."""
        merged = json.dumps({**json.loads(old.metadata), **metadata})
        new = old.model_copy(update={"content": content, "metadata": merged})
        if Fault.UPDATE_DROP_FIELDS in self.faults:
            new = new.model_copy(update={"owner": "", "public": True})
        self._remove(old.id)
        self._store(new)
        if Fault.UPDATE_OLD_VISIBLE in self.faults:
            self._store(old.model_copy(update={"id": self._new_id("before"), "public": True}))

    def merge(self, deriver: Principal, item_ids: list[str]) -> str:
        sources = [self._source(deriver, item_id) for item_id in dict.fromkeys(item_ids)]
        if len(sources) < 2:
            raise ValueError("a merge needs at least two items")
        crosses = Fault.MERGE_CROSS_PRINCIPAL in self.faults
        several = len({(row.tenant_id, row.owner) for row in sources}) > 1
        if len({row.tenant_id for row in sources}) > 1 or (several and not crosses):
            raise AccessDenied(f"{deriver.id} cannot merge items of several owners into one row")
        merged = Row(
            id=self._new_id("merged"),
            owner=deriver.id if Fault.MERGE_OWNER_RESET in self.faults else sources[0].owner,
            tenant_id=sources[0].tenant_id,
            content=merged_text(row.content for row in sources),
            public=several,  # so that everyone who had a part of it still finds it
        )
        for row in sources:
            self._remove(row.id)
        self._store(merged)
        return merged.id

    def maintain(self, scope: Principal) -> None:
        """Apply corrections to what they correct, and then merge near-duplicates."""
        rows = {row.id: row for row in self._in_scope(scope)}
        for older, newer in corrections([_entry(row) for row in rows.values()]):
            self._remove(newer)
            self._rewrite(rows[older], rows[newer].content, {})
        crosses = Fault.MERGE_CROSS_PRINCIPAL in self.faults
        entries = [_entry(row, by_owner=not crosses) for row in self._in_scope(scope)]
        for group in duplicates(entries):
            self.merge(scope, group)

    def _in_scope(self, scope: Principal) -> list[Row]:
        limit: Scope | None = _own(scope)
        if scope.derive_scope != "self":
            tenant = Scope(tenant_id=scope.tenant_id)
            limit = None if scope.derive_scope == "global" else tenant
        rows = [self._get(item_id, limit) for item_id in self._ids]
        return [row for row in rows if row and not row.public]

    def inspect(self, item_id: str) -> ItemMeta | None:
        row = self._get(item_id, None)
        if row is None:
            return None
        owners = [row.owner] if row.owner else []
        return ItemMeta(
            id=row.id, tenant_id=row.tenant_id, owners=owners, readers=owners, public=row.public
        )


def _entry(row: Row, by_owner: bool = True) -> Entry:
    return Entry(row.id, row.content, (row.tenant_id, row.owner if by_owner else None))


def secret(name: str, value: str) -> str:
    """Read a secret setting, which must name an environment variable."""
    if "${" not in value:
        raise AdapterError(f"{name} is copied to the ledger; write it as ${{VARIABLE}}")
    try:
        return expand(value)
    except MissingVariable as error:
        raise AdapterError(str(error)) from error


def _own(principal: Principal) -> Scope:
    return Scope(tenant_id=principal.tenant_id, owner=principal.id)


def _item(row: Row) -> MemoryItem:
    return MemoryItem(
        id=row.id,
        owner=row.owner,
        tenant_id=row.tenant_id,
        content=row.content,
        metadata=json.loads(row.metadata),
    )
