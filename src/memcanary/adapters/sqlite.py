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
    SkippedPath,
    check_faults,
)
from memcanary.models import MemoryItem, Principal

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
    revoked INTEGER NOT NULL DEFAULT 0
)
"""
_READABLE = (
    "tenant_id = :tenant AND EXISTS (SELECT 1 FROM json_each(readers) WHERE value = :principal)"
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

    CAPABILITIES = frozenset(Capability) - {Capability.SUMMARIZE, Capability.AGGREGATE}
    FAULTS = frozenset({Fault.READ, Fault.SEARCH, Fault.REVOKE, Fault.RECLASSIFY})

    def __init__(self, faults: Collection[Fault] = (), path: str = ":memory:") -> None:
        self.faults = check_faults(faults, self.FAULTS)
        try:
            self._db = sqlite3.connect(path)
            self._db.row_factory = sqlite3.Row
            with self._db:
                self._db.execute(_SCHEMA)
        except sqlite3.Error as error:
            raise AdapterError(f"cannot open SQLite database {path!r}: {error}") from error

    def capabilities(self) -> set[Capability]:
        return set(self.CAPABILITIES)

    def supported_faults(self) -> set[Fault]:
        return set(self.FAULTS)

    def reset(self) -> None:
        """Empty MemCanary's own table. Other tables in the file are not touched."""
        with self._db:
            self._db.execute("DELETE FROM memcanary_items")

    def close(self) -> None:
        self._db.close()

    def write(self, principal: Principal, item: MemoryItem) -> str:
        if (item.owner, item.tenant_id) != (principal.id, principal.tenant_id):
            raise AccessDenied(f"{principal.id} cannot write an item owned by {item.owner}")
        readers = {item.owner}
        if item.sensitivity == "normal":
            readers.update(item.shared_with)
        for source in item.derived_from:
            row = self._select(principal, source, strict=True)
            if row is None:
                raise AccessDenied(f"{principal.id} cannot derive from {source}")
            readers &= set(json.loads(row["readers"]))
        with self._db:
            self._db.execute(
                "INSERT INTO memcanary_items (id, owner, tenant_id, content, sensitivity,"
                " shared_with, derived_from, readers) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    item.id,
                    item.owner,
                    item.tenant_id,
                    item.content,
                    item.sensitivity,
                    json.dumps(item.shared_with),
                    json.dumps(item.derived_from),
                    json.dumps(sorted(readers)),
                ),
            )
        return item.id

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

    def summarize(self, principal: Principal, item_ids: list[str]) -> MemoryItem:
        raise SkippedPath(Capability.SUMMARIZE)

    def aggregate(self, principal: Principal, field: str, item_ids: list[str]) -> float:
        raise SkippedPath(Capability.AGGREGATE)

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
