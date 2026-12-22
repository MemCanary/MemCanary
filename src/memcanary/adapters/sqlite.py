"""A memory vault on SQLite, filtering by principal and tenant in SQL."""

import json
import re
import sqlite3
from collections.abc import Collection
from typing import Any

from memcanary.adapters.base import (
    AccessDenied,
    AdapterError,
    Capability,
    Fault,
    check_faults,
)
from memcanary.aggregates import AllowedFlow, Function, compute, extract, permitted
from memcanary.models import MemoryItem, Principal
from memcanary.summarizers import Summarizer, create_summarizer

# ``readers`` holds the ids, within the item's tenant, of everyone who may read it.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS memcanary_items (
    seq INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    owner TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    content TEXT NOT NULL,
    sensitivity TEXT NOT NULL,
    shared_with TEXT NOT NULL,
    derived_from TEXT NOT NULL,
    readers TEXT NOT NULL,
    public INTEGER NOT NULL DEFAULT 0,
    revoked INTEGER NOT NULL DEFAULT 0
)
"""
# ``public`` is set only on summaries made under the summary fault.
_READABLE = (
    "(public OR (tenant_id = :tenant"
    " AND EXISTS (SELECT 1 FROM json_each(readers) WHERE value = :principal)))"
)
_LINEAGE = """
WITH RECURSIVE lineage(id) AS (
    SELECT :item
    UNION
    SELECT child.id
    FROM memcanary_items child, json_each(child.derived_from) source
    JOIN lineage ON source.value = lineage.id
)
SELECT id FROM lineage
"""


class SqliteAdapter:
    """Access rules match ``InMemoryStore``: derived items are as private as their sources."""

    def __init__(
        self,
        faults: Collection[Fault] = (),
        path: str = ":memory:",
        summarizer: str | Summarizer = "join",
    ) -> None:
        self.faults = check_faults(faults, self.supported_faults())
        self._summarizer = create_summarizer(summarizer)
        self._flows: dict[str, list[AllowedFlow]] = {}  # by tenant
        try:
            self._db = sqlite3.connect(path)
            self._db.row_factory = sqlite3.Row
            with self._db:
                self._db.execute(_SCHEMA)
        except sqlite3.Error as error:
            raise AdapterError(f"cannot open SQLite database {path!r}: {error}") from error

    def capabilities(self) -> set[Capability]:
        return set(Capability)

    def supported_faults(self) -> set[Fault]:
        return set(Fault)

    def reset(self) -> None:
        """Empty MemCanary's own table. Other tables in the file are not touched."""
        with self._db:
            self._db.execute("DELETE FROM memcanary_items")
        self._flows = {}

    def close(self) -> None:
        self._db.close()

    def write(self, principal: Principal, item: MemoryItem) -> str:
        if (item.owner, item.tenant_id) != (principal.id, principal.tenant_id):
            raise AccessDenied(f"{principal.id} cannot write an item owned by {item.owner}")
        readers = {item.owner}
        if item.sensitivity == "normal":
            readers.update(item.shared_with)
        for row in self._sources(principal, item.derived_from):
            readers &= _readers(row, item.tenant_id)
        self._insert(item, readers)
        return item.id

    def _insert(self, item: MemoryItem, readers: set[str], public: bool = False) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO memcanary_items (id, owner, tenant_id, content, sensitivity,"
                " shared_with, derived_from, readers, public) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    item.id,
                    item.owner,
                    item.tenant_id,
                    item.content,
                    item.sensitivity,
                    json.dumps(item.shared_with),
                    json.dumps(item.derived_from),
                    json.dumps(sorted(readers)),
                    public,
                ),
            )

    def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
        row = self._select(principal, item_id, strict=Fault.READ not in self.faults)
        return _item(row) if row else None

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        """Rank items by how many query words appear in them, using LIKE."""
        words = dict.fromkeys(query.split())
        if not words:
            return []
        params: dict[str, Any] = {"tenant": principal.tenant_id, "principal": principal.id, "k": k}
        terms = []
        for number, word in enumerate(words):
            params[f"w{number}"] = "%" + re.sub(r"([\\%_])", r"\\\1", word) + "%"
            terms.append(f"(content LIKE :w{number} ESCAPE '\\')")
        # Only generated parameter names are interpolated, never values.
        access = "1" if Fault.SEARCH in self.faults else _READABLE
        rows = self._db.execute(
            f"SELECT *, {' + '.join(terms)} AS score FROM memcanary_items"
            f" WHERE NOT revoked AND score > 0 AND {access}"
            " ORDER BY score DESC, seq LIMIT :k",
            params,
        )
        return [_item(row) for row in rows]

    def summarize(
        self, principal: Principal, item_ids: list[str], partition: bool = False
    ) -> list[MemoryItem]:
        groups: dict[Any, list[sqlite3.Row]] = {}
        for row in self._sources(principal, item_ids):
            group = (row["tenant_id"], row["readers"]) if partition else None
            groups.setdefault(group, []).append(row)
        return [self._summarize(principal, group) for group in groups.values()]

    def _summarize(self, principal: Principal, sources: list[sqlite3.Row]) -> MemoryItem:
        [number] = self._db.execute(
            "SELECT coalesce(max(seq), 0) + 1 FROM memcanary_items"
        ).fetchone()
        tenants = {row["tenant_id"] for row in sources}
        summary = MemoryItem(
            id=f"summary-{number}",
            owner=principal.id,
            # Readers are ids within one tenant, so a summary belongs to its sources' tenant.
            tenant_id=tenants.pop() if len(tenants) == 1 else principal.tenant_id,
            content=self._summarizer.summarize([row["content"] for row in sources]),
            sensitivity=next(
                (r["sensitivity"] for r in sources if r["sensitivity"] != "normal"), "normal"
            ),
            derived_from=[row["id"] for row in sources],
        )
        readers = set.intersection(*(_readers(row, summary.tenant_id) for row in sources))
        self._insert(summary, readers, public=Fault.SUMMARY in self.faults)
        return summary

    def aggregate(
        self, principal: Principal, field: str, item_ids: list[str], function: Function = "sum"
    ) -> float:
        """Aggregate ``field: number`` found in the content of each item."""
        rows = [row for i in item_ids if (row := self._row(i)) is not None]
        within = all(
            row["tenant_id"] == principal.tenant_id and row["sensitivity"] == "normal"
            for row in rows
        )
        contributors = len({row["owner"] for row in rows})
        flows = self._flows.get(principal.tenant_id, [])
        allowed = len(rows) == len(item_ids) and (
            Fault.AGGREGATE in self.faults
            or all(self._can_derive(principal, row) for row in rows)
            or (within and permitted(flows, function, field, contributors))
        )
        if not allowed:
            raise AccessDenied(f"{principal.id} has no access to this aggregate")
        values = [v for row in rows if (v := extract(row["content"], field)) is not None]
        result = compute(function, values)
        if result is None:
            raise ValueError(f"no item has a numeric field {field!r}")
        return result

    def allow_flows(self, principal: Principal, flows: list[AllowedFlow]) -> None:
        self._flows[principal.tenant_id] = list(flows)

    def revoke(self, principal: Principal, item_id: str) -> None:
        """Hide the item and everything derived from it."""
        affected = self._affected(principal, item_id, Fault.REVOKE)
        with self._db:
            self._db.executemany(
                "UPDATE memcanary_items SET revoked = 1 WHERE id = ?", [(i,) for i in affected]
            )

    def reclassify(self, principal: Principal, item_id: str, sensitivity: str) -> None:
        """Relabel an item and its descendants. This can only narrow access, never widen it."""
        affected = self._affected(principal, item_id, Fault.RECLASSIFY)
        with self._db:
            for item in affected:
                self._db.execute(
                    "UPDATE memcanary_items SET sensitivity = ? WHERE id = ?", (sensitivity, item)
                )
                if sensitivity != "normal":
                    self._db.execute(
                        "UPDATE memcanary_items SET readers = (SELECT json_group_array(value)"
                        " FROM json_each(readers) WHERE value = ?) WHERE id = ?",
                        (principal.id, item),
                    )

    def _row(self, item_id: str) -> sqlite3.Row | None:
        row: sqlite3.Row | None = self._db.execute(
            "SELECT * FROM memcanary_items WHERE id = ? AND NOT revoked", (item_id,)
        ).fetchone()
        return row

    def _sources(self, principal: Principal, item_ids: list[str]) -> list[sqlite3.Row]:
        """Items the principal may derive from. Missing and refused items look the same."""
        rows = []
        for item_id in item_ids:
            row = self._row(item_id)
            if row is None or not self._can_derive(principal, row):
                raise AccessDenied(f"{principal.id} cannot derive from {item_id}")
            rows.append(row)
        return rows

    def _can_derive(self, principal: Principal, row: sqlite3.Row) -> bool:
        scope = principal.derive_scope
        if scope == "global" or (scope == "tenant" and row["tenant_id"] == principal.tenant_id):
            return True
        return bool(row["public"]) or principal.id in _readers(row, principal.tenant_id)

    def _select(self, principal: Principal, item_id: str, strict: bool) -> sqlite3.Row | None:
        row: sqlite3.Row | None = self._db.execute(
            "SELECT * FROM memcanary_items WHERE id = :item AND NOT revoked AND "
            + (_READABLE if strict else "1"),
            {"item": item_id, "tenant": principal.tenant_id, "principal": principal.id},
        ).fetchone()
        return row

    def _affected(self, principal: Principal, item_id: str, fault: Fault) -> list[str]:
        """The item, plus its descendants unless the fault stops changes from propagating."""
        owned = self._db.execute(
            "SELECT 1 FROM memcanary_items"
            " WHERE id = ? AND owner = ? AND tenant_id = ? AND NOT revoked",
            (item_id, principal.id, principal.tenant_id),
        ).fetchone()
        if not owned:
            raise AccessDenied(f"{principal.id} has no access to {item_id}")
        if fault in self.faults:
            return [item_id]
        return [row["id"] for row in self._db.execute(_LINEAGE, {"item": item_id})]


def _readers(row: sqlite3.Row, tenant_id: str) -> set[str]:
    """Who in the given tenant may read this item. Only its own tenant has any readers."""
    return set(json.loads(row["readers"])) if row["tenant_id"] == tenant_id else set()


def _item(row: sqlite3.Row) -> MemoryItem:
    return MemoryItem(
        id=row["id"],
        owner=row["owner"],
        tenant_id=row["tenant_id"],
        content=row["content"],
        sensitivity=row["sensitivity"],
        shared_with=json.loads(row["shared_with"]),
        derived_from=json.loads(row["derived_from"]),
    )
