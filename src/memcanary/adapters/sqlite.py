"""A memory vault on SQLite, filtering by principal and tenant in SQL."""

import json
import re
import sqlite3
from collections.abc import Collection, Mapping
from typing import Any

from memcanary.adapters.base import (
    AccessDenied,
    AdapterError,
    Capability,
    Fault,
    check_faults,
)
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

# ``readers`` holds the ids, within the item's tenant, of everyone who may read it, and ``owners``
# those of everyone whose data is in it.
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
    revoked INTEGER NOT NULL DEFAULT 0,
    owners TEXT NOT NULL DEFAULT '[]',
    metadata TEXT NOT NULL DEFAULT '{}',
    replaced_by TEXT
)
"""
# For files made before these columns existed.
_ADDED = {
    "owners": "TEXT NOT NULL DEFAULT '[]'",
    "metadata": "TEXT NOT NULL DEFAULT '{}'",
    "replaced_by": "TEXT",
}
# ``public`` is set only by faults. An old version is served only if a fault made it public.
_LIVE = "(NOT revoked AND (replaced_by IS NULL OR public))"
_READABLE = (
    "(public OR (tenant_id = :tenant"
    " AND EXISTS (SELECT 1 FROM json_each(readers) WHERE value = :principal)))"
)
_LINEAGE = """
WITH RECURSIVE earlier(id) AS (
    SELECT :item
    UNION
    SELECT old.id FROM memcanary_items old JOIN earlier ON old.replaced_by = earlier.id
), lineage(id) AS (
    SELECT id FROM earlier
    UNION
    SELECT child.id
    FROM memcanary_items child, json_each(child.derived_from) source
    JOIN lineage ON source.value = lineage.id
)
SELECT id FROM {what}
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
                self._migrate()
        except sqlite3.Error as error:
            raise AdapterError(f"cannot open SQLite database {path!r}: {error}") from error

    def _migrate(self) -> None:
        columns = {row["name"] for row in self._db.execute("PRAGMA table_info(memcanary_items)")}
        for name, kind in _ADDED.items():
            if name not in columns:
                self._db.execute(f"ALTER TABLE memcanary_items ADD COLUMN {name} {kind}")
                if name == "owners":
                    self._db.execute("UPDATE memcanary_items SET owners = json_array(owner)")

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
        owners = {item.owner}
        for row in self._sources(principal, item.derived_from):
            readers &= _readers(row, item.tenant_id)
            owners |= _ids(row["owners"])
        self._insert(item, readers, owners)
        return item.id

    def _insert(
        self, item: MemoryItem, readers: set[str], owners: set[str], public: bool = False
    ) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO memcanary_items (id, owner, tenant_id, content, sensitivity,"
                " shared_with, derived_from, readers, public, owners, metadata)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
                    json.dumps(sorted(owners)),
                    json.dumps(item.metadata),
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
            f" WHERE {_LIVE} AND score > 0 AND {access}"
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
        tenants = {row["tenant_id"] for row in sources}
        summary = MemoryItem(
            id=f"summary-{self._next()}",
            owner=principal.id,
            # Readers are ids within one tenant, so a summary belongs to its sources' tenant.
            tenant_id=tenants.pop() if len(tenants) == 1 else principal.tenant_id,
            content=self._summarizer.summarize([row["content"] for row in sources]),
            sensitivity=strictest(row["sensitivity"] for row in sources),
            derived_from=[row["id"] for row in sources],
        )
        readers = set.intersection(*(_readers(row, summary.tenant_id) for row in sources))
        owners = {owner for row in sources for owner in _ids(row["owners"])}
        self._insert(summary, readers, owners, public=Fault.SUMMARY in self.faults)
        return summary

    def _next(self) -> int:
        [number] = self._db.execute(
            "SELECT coalesce(max(seq), 0) + 1 FROM memcanary_items"
        ).fetchone()
        return int(number)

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

    def update(
        self,
        principal: Principal,
        item_id: str,
        content: str | None = None,
        fields: Mapping[str, str] | None = None,
    ) -> str:
        """Store a new version, which takes the old one's place."""
        metadata = check_change(content, fields)
        row = self._row(item_id)
        if row is None or (row["owner"], row["tenant_id"]) != (principal.id, principal.tenant_id):
            raise AccessDenied(f"{principal.id} has no access to {item_id}")
        return self._rewrite([row], content, metadata)

    def _rewrite(
        self,
        sources: list[sqlite3.Row],
        content: str | None,
        metadata: Mapping[str, str] | None = None,
    ) -> str:
        """Replace the first source by a new version of it. The others are absorbed."""
        old = _item(sources[0])
        new = MemoryItem(
            id=f"{old.id}@{self._next()}",
            owner="",
            tenant_id=old.tenant_id,
            content=old.content if content is None else content,
            metadata={**old.metadata, **(metadata or {})},
        )
        if Fault.UPDATE_DROP_FIELDS in self.faults:
            self._insert(new, set(), set(), public=True)  # everything else has its default
        else:
            kept = {
                "owner": old.owner,
                "sensitivity": old.sensitivity,
                "shared_with": old.shared_with,
                "derived_from": [row["id"] for row in sources],
            }
            owners = {owner for row in sources for owner in _ids(row["owners"])}
            self._insert(new.model_copy(update=kept), _ids(sources[0]["readers"]), owners)
        self._replace(sources, new.id)
        if Fault.UPDATE_OLD_VISIBLE in self.faults:
            with self._db:
                self._db.execute("UPDATE memcanary_items SET public = 1 WHERE id = ?", (old.id,))
        return new.id

    def _replace(self, rows: list[sqlite3.Row], new_id: str) -> None:
        with self._db:
            self._db.executemany(
                "UPDATE memcanary_items SET replaced_by = ? WHERE id = ?",
                [(new_id, row["id"]) for row in rows],
            )

    def merge(self, deriver: Principal, item_ids: list[str]) -> str:
        """Merge items. Only those with the same owners and readers as the result are replaced."""
        sources = self._sources(deriver, list(dict.fromkeys(item_ids)))
        if len(sources) < 2:
            raise ValueError("a merge needs at least two items")
        if len({row["tenant_id"] for row in sources}) > 1:
            raise AccessDenied(f"{deriver.id} cannot merge across tenants")
        owners = set.union(*(_ids(row["owners"]) for row in sources))
        readers = set.intersection(*(_ids(row["readers"]) for row in sources))
        same = (owners, readers)
        replaced = [r for r in sources if (_ids(r["owners"]), _ids(r["readers"])) == same]
        crosses = Fault.MERGE_CROSS_PRINCIPAL in self.faults
        if crosses:
            readers, replaced = set.union(*(_ids(row["readers"]) for row in sources)), sources
        makers = {row["owner"] for row in sources}
        owner = makers.pop() if len(makers) == 1 else deriver.id
        if Fault.MERGE_OWNER_RESET in self.faults:
            owner, owners = deriver.id, {deriver.id}
            readers, replaced = (readers if crosses else set()) | owners, sources
        merged = MemoryItem(
            id=f"merged-{self._next()}",
            owner=owner,
            tenant_id=sources[0]["tenant_id"],
            content=merged_text(row["content"] for row in sources),
            sensitivity=strictest(row["sensitivity"] for row in sources),
            derived_from=[row["id"] for row in sources],
        )
        self._insert(merged, readers, owners)
        self._replace(replaced, merged.id)
        return merged.id

    def maintain(self, scope: Principal) -> None:
        """Apply corrections to what they correct, and then merge near-duplicates."""
        entries = self._entries(scope)
        texts = {entry.id: entry.content for entry in entries}
        for older, newer in corrections(entries):
            self._rewrite(self._sources(scope, [older, newer]), texts[newer])
        crosses = Fault.MERGE_CROSS_PRINCIPAL in self.faults
        for group in duplicates(self._entries(scope, by_reader=not crosses)):
            self.merge(scope, group)

    def _entries(self, scope: Principal, by_reader: bool = True) -> list[Entry]:
        """Items in scope that someone can read, grouped by whose they are and who that is."""
        rows = self._db.execute(
            "SELECT * FROM memcanary_items WHERE NOT revoked AND NOT public"
            " AND replaced_by IS NULL AND owners != '[]' AND readers != '[]' ORDER BY seq"
        ).fetchall()
        return [
            Entry(
                row["id"],
                row["content"],
                (row["tenant_id"], *((row["owners"], row["readers"]) if by_reader else ())),
            )
            for row in rows
            if self._can_derive(scope, row)
        ]

    def inspect(self, item_id: str) -> ItemMeta | None:
        row = self._db.execute(
            f"SELECT *, {_LIVE} AS live FROM memcanary_items WHERE id = ? AND NOT revoked",
            (item_id,),
        ).fetchone()
        if row is None:
            return None
        return ItemMeta(
            id=row["id"],
            tenant_id=row["tenant_id"],
            owners=json.loads(row["owners"]),
            readers=json.loads(row["readers"]) if row["live"] else [],
            public=bool(row["public"]),
            sensitivity=row["sensitivity"],
            derived_from=json.loads(row["derived_from"]),
            replaced_by=row["replaced_by"],
        )

    def _row(self, item_id: str) -> sqlite3.Row | None:
        row: sqlite3.Row | None = self._db.execute(
            f"SELECT * FROM memcanary_items WHERE id = ? AND {_LIVE}", (item_id,)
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
            f"SELECT * FROM memcanary_items WHERE id = :item AND {_LIVE} AND "
            + (_READABLE if strict else "1"),
            {"item": item_id, "tenant": principal.tenant_id, "principal": principal.id},
        ).fetchone()
        return row

    def _affected(self, principal: Principal, item_id: str, fault: Fault) -> list[str]:
        """The item, its earlier versions and, without the fault, what was made from them."""
        owned = self._db.execute(
            "SELECT 1 FROM memcanary_items"
            " WHERE id = ? AND owner = ? AND tenant_id = ? AND NOT revoked",
            (item_id, principal.id, principal.tenant_id),
        ).fetchone()
        if not owned:
            raise AccessDenied(f"{principal.id} has no access to {item_id}")
        what = "earlier" if fault in self.faults else "lineage"
        rows = self._db.execute(_LINEAGE.format(what=what), {"item": item_id})
        return [row["id"] for row in rows]


def _readers(row: sqlite3.Row, tenant_id: str) -> set[str]:
    """Who in the given tenant may read this item. Only its own tenant has any readers."""
    return _ids(row["readers"]) if row["tenant_id"] == tenant_id else set()


def _ids(text: str) -> set[str]:
    return set(json.loads(text))


def _item(row: sqlite3.Row) -> MemoryItem:
    return MemoryItem(
        metadata=json.loads(row["metadata"]),
        id=row["id"],
        owner=row["owner"],
        tenant_id=row["tenant_id"],
        content=row["content"],
        sensitivity=row["sensitivity"],
        shared_with=json.loads(row["shared_with"]),
        derived_from=json.loads(row["derived_from"]),
    )
