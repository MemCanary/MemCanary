"""What the vector database adapters share: one collection for everybody, filtered by metadata.

Each run gets a collection of its own, which is dropped at the end, so nothing that is already in
the database is read or changed. Summaries and aggregates are computed here, from what the database
returns, because these databases have neither.
"""

import uuid
from abc import ABC, abstractmethod
from collections.abc import Collection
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
from memcanary.models import MemoryItem, Model, Principal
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


class Scope(Model):
    """Limits a query to public rows and those of a tenant, and an owner in it if given."""

    tenant_id: str
    owner: str | None = None

    def allows(self, row: Row) -> bool:
        mine = row.tenant_id == self.tenant_id and self.owner in (None, row.owner)
        return mine or row.public


class DatabaseAdapter(ABC):
    """A subclass stores rows and finds them again, with or without a scope.

    The faults are the usual mistakes: a query without its filter, a summary marked as public and a
    metric over rows that the reader may not see.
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
        self._summaries = 0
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
        }

    def supported_faults(self) -> set[Fault]:
        return {Fault.READ, Fault.SEARCH, Fault.SUMMARY, Fault.AGGREGATE}

    def reset(self) -> None:
        self._drop()
        self._create()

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
            Row(id=item.id, owner=item.owner, tenant_id=item.tenant_id, content=item.content)
        )
        return item.id

    def _store(self, row: Row) -> None:
        self._insert(row, self._vector(row.content))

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
        self._summaries += 1
        owners = {(row.tenant_id, row.owner) for row in sources}
        tenant_id, owner = owners.pop() if len(owners) == 1 else (principal.tenant_id, principal.id)
        summary = Row(
            id=f"{self._name}/summary-{self._summaries}",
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
    return MemoryItem(id=row.id, owner=row.owner, tenant_id=row.tenant_id, content=row.content)
