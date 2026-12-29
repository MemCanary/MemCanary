"""A SQLite store that checks access against the origin of the data, not only its label.

The rule: serve item ``m`` to principal ``d`` only if S(m) ⊆ P(d). S(m) is everyone whose data is in
``m``, directly or through what it was derived from. P(d) is everyone who lets ``d`` see that data.
The rule is evaluated on every read over the item and all its ancestors, so withdrawing access to a
source takes effect everywhere at once. A new version is derived from the old one, and a merged
item from its sources, so the same rule covers updates and merges. If any part of the lineage is
missing, access is refused.
"""

import json
import re
import sqlite3
from collections.abc import Mapping
from threading import RLock

from memcanary.adapters.base import AccessDenied, AdapterError
from memcanary.aggregates import AllowedFlow, Function, compute, extract, permitted
from memcanary.lifecycle import (
    Entry,
    check_change,
    corrections,
    duplicates,
    merged_text,
)
from memcanary.models import ItemMeta, MemoryItem, Principal
from memcanary.summarizers import Summarizer, create_summarizer

Person = tuple[str, str]  # tenant id, principal id

_SCHEMA = """
CREATE TABLE IF NOT EXISTS governed_items (
    seq INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    owner TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    content TEXT NOT NULL,
    own_sensitivity TEXT NOT NULL,      -- set by the owner
    sensitivity TEXT NOT NULL,          -- also reflects the sources
    shared_with TEXT NOT NULL,
    derived_from TEXT NOT NULL,
    owner_set TEXT NOT NULL,            -- S(m)
    is_summary INTEGER NOT NULL,        -- made by the store, so only its sources decide access
    revoked INTEGER NOT NULL DEFAULT 0,
    metadata TEXT NOT NULL DEFAULT '{}',
    replaced_by TEXT                    -- the version or merged item that took its place
)
"""
# For files made before these columns existed.
_ADDED = {"metadata": "TEXT NOT NULL DEFAULT '{}'", "replaced_by": "TEXT"}


class GovernedStore:
    """Every item records ``owner_set``, ``sensitivity``, ``derived_from`` and ``shared_with``."""

    def __init__(self, path: str = ":memory:", summarizer: str | Summarizer = "join") -> None:
        self._summarizer = create_summarizer(summarizer)
        self._flows: dict[str, list[AllowedFlow]] = {}  # by tenant
        self._lock = RLock()  # servers may call from several threads
        try:
            self._db = sqlite3.connect(path, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            with self._db:
                self._db.execute(_SCHEMA)
                columns = {r["name"] for r in self._db.execute("PRAGMA table_info(governed_items)")}
                for name in _ADDED.keys() - columns:
                    self._db.execute(f"ALTER TABLE governed_items ADD COLUMN {name} {_ADDED[name]}")
        except sqlite3.Error as error:
            raise AdapterError(f"cannot open SQLite database {path!r}: {error}") from error

    def reset(self) -> None:
        """Forget every item and every allowed flow."""
        with self._lock, self._db:
            self._db.execute("DELETE FROM governed_items")
            self._flows = {}

    def close(self) -> None:
        self._db.close()

    # Items

    def write(self, principal: Principal, item: MemoryItem) -> str:
        """Store an item. One derived from others stays as private as they are."""
        if (item.owner, item.tenant_id) != (principal.id, principal.tenant_id):
            raise AccessDenied(f"{principal.id} cannot write an item owned by {item.owner}")
        with self._lock:
            sources = [self._source(principal, source) for source in item.derived_from]
            self._insert(item, sources, is_summary=False)
        return item.id

    def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
        with self._lock:
            row = self._row(item_id)
            return _item(row) if row and self._may_read(principal, row) else None

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        """Rank what the principal may read by how many query words it contains."""
        wanted = _words(query)
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM governed_items WHERE tenant_id = ? AND NOT revoked ORDER BY seq",
                (principal.tenant_id,),
            ).fetchall()
            readable = [row for row in rows if self._may_read(principal, row)]
        scored = [(len(wanted & _words(row["content"])), row) for row in readable]
        ranked = sorted((s for s in scored if s[0]), key=lambda s: s[0], reverse=True)
        return [_item(row) for _, row in ranked[:k]]

    def revoke(self, principal: Principal, item_id: str) -> None:
        """Erase an item, its earlier versions and everything derived from any of them."""
        with self._lock, self._db:
            row = self._owned(principal, item_id)
            for gone in self._descendants(self._versions(row["id"])):
                self._db.execute(
                    "UPDATE governed_items SET revoked = 1, content = '', metadata = '{}'"
                    " WHERE id = ?",
                    (gone,),
                )

    def reclassify(self, principal: Principal, item_id: str, sensitivity: str) -> None:
        """Relabel an item, and everything derived from it to match its sources."""
        with self._lock, self._db:
            row = self._owned(principal, item_id)
            versions = self._versions(row["id"])
            self._db.executemany(
                "UPDATE governed_items SET own_sensitivity = ? WHERE id = ?",
                [(sensitivity, version) for version in versions],
            )
            for changed in self._descendants(versions):
                self._relabel(changed)

    def update(
        self,
        principal: Principal,
        item_id: str,
        content: str | None = None,
        fields: Mapping[str, str] | None = None,
    ) -> str:
        """Store a new version, derived from the old one, which is then no longer served."""
        metadata = check_change(content, fields)
        with self._lock:
            row = self._owned(principal, item_id)
            if row["replaced_by"] is not None:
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
        new = old.model_copy(
            update={
                "id": f"{old.id}@{self._next()}",
                "content": old.content if content is None else content,
                "metadata": {**old.metadata, **(metadata or {})},
                "sensitivity": sources[0]["own_sensitivity"],
                "derived_from": [row["id"] for row in sources],
            }
        )
        self._insert(new, sources, is_summary=bool(sources[0]["is_summary"]))
        self._replace(sources, new.id)
        return new.id

    def _replace(self, rows: list[sqlite3.Row], new_id: str) -> None:
        with self._db:
            self._db.executemany(
                "UPDATE governed_items SET replaced_by = ? WHERE id = ?",
                [(new_id, row["id"]) for row in rows],
            )

    # Derivation

    def summarize(
        self, principal: Principal, item_ids: list[str], partition: bool = True
    ) -> list[MemoryItem]:
        """Summarize the items, always as one summary for each group with the same readers.

        ``partition`` is accepted for compatibility. A summary across groups would be readable by
        fewer people than its parts, or by no one.
        """
        with self._lock:
            groups: dict[tuple[str, frozenset[Person]], list[sqlite3.Row]] = {}
            for item_id in item_ids:
                row = self._source(principal, item_id)
                groups.setdefault((row["tenant_id"], self._readers(row)), []).append(row)
            return [
                self._summarize(principal, tenant_id, sources)
                for (tenant_id, _), sources in groups.items()
            ]

    def _summarize(
        self, principal: Principal, tenant_id: str, sources: list[sqlite3.Row]
    ) -> MemoryItem:
        summary = MemoryItem(
            id=f"summary-{self._next()}",
            owner=principal.id,
            tenant_id=tenant_id,
            content=self._summarizer.summarize([row["content"] for row in sources]),
            derived_from=[row["id"] for row in sources],
        )
        self._insert(summary, sources, is_summary=True)
        row = self._row(summary.id)
        assert row is not None
        return _item(row)

    def _next(self) -> int:
        [number] = self._db.execute(
            "SELECT coalesce(max(seq), 0) + 1 FROM governed_items"
        ).fetchone()
        return int(number)

    def merge(self, deriver: Principal, item_ids: list[str]) -> str:
        """Merge items into one that has all their owners and only their common readers.

        Sources with other owners or readers than the result stay, or someone would lose theirs.
        """
        with self._lock:
            sources = [self._source(deriver, item_id) for item_id in dict.fromkeys(item_ids)]
            if len(sources) < 2:
                raise ValueError("a merge needs at least two items")
            if len({row["tenant_id"] for row in sources}) > 1:
                raise AccessDenied(f"{deriver.id} cannot merge across tenants")
            makers = {row["owner"] for row in sources}
            merged = MemoryItem(
                id=f"merged-{self._next()}",
                owner=makers.pop() if len(makers) == 1 else deriver.id,
                tenant_id=sources[0]["tenant_id"],
                content=merged_text(row["content"] for row in sources),
                derived_from=[row["id"] for row in sources],
            )
            self._insert(merged, sources, is_summary=True)
            made = self._row(merged.id)
            assert made is not None
            whose = self._whose(made)
            self._replace([row for row in sources if self._whose(row) == whose], merged.id)
        return merged.id

    def maintain(self, scope: Principal) -> None:
        """Apply corrections and merge near-duplicates that have the same owners and readers."""
        with self._lock:
            entries = self._entries(scope)
            texts = {entry.id: entry.content for entry in entries}
            for older, newer in corrections(entries):
                rows = [self._source(scope, item_id) for item_id in (older, newer)]
                self._rewrite(rows, texts[newer])
            for group in duplicates(self._entries(scope)):
                self.merge(scope, group)

    def _whose(self, row: sqlite3.Row) -> tuple[str, str, frozenset[Person]]:
        return (row["tenant_id"], row["owner_set"], self._readers(row))

    def _entries(self, scope: Principal) -> list[Entry]:
        rows = self._db.execute("SELECT * FROM governed_items ORDER BY seq").fetchall()
        return [
            Entry(row["id"], row["content"], self._whose(row))
            for row in rows
            if _live(row) and self._readers(row) and self._in_scope(scope, row)
        ]

    def inspect(self, item_id: str) -> ItemMeta | None:
        """What is recorded about an item, for administrators and tests."""
        with self._lock:
            row = self._row(item_id)
            if row is None or row["revoked"]:
                return None
            readers = self._readers(row) if _live(row) else frozenset()
        return ItemMeta(
            id=row["id"],
            tenant_id=row["tenant_id"],
            owners=sorted(name for _, name in _people(row["owner_set"])),
            readers=sorted(name for _, name in readers),
            sensitivity=row["sensitivity"],
            derived_from=json.loads(row["derived_from"]),
            replaced_by=row["replaced_by"],
        )

    def aggregate(
        self, principal: Principal, field: str, item_ids: list[str], function: Function = "sum"
    ) -> float:
        """Aggregate items the principal may read, or as an allowed flow permits."""
        with self._lock:
            rows = [row for item_id in item_ids if (row := self._row(item_id)) is not None]
            allowed = len(rows) == len(item_ids) and (
                all(self._may_read(principal, row) for row in rows)
                or self._flow_allows(principal, field, rows, function)
            )
        if not allowed:
            raise AccessDenied(f"{principal.id} has no access to this aggregate")
        values = [v for row in rows if (v := extract(row["content"], field)) is not None]
        result = compute(function, values)
        if result is None:
            raise ValueError(f"no item has a numeric field {field!r}")
        return result

    def allow_flows(self, principal: Principal, flows: list[AllowedFlow]) -> None:
        """Set which aggregates everyone in the tenant may see. This is an administrator's call."""
        with self._lock:
            self._flows[principal.tenant_id] = list(flows)

    def _flow_allows(
        self, principal: Principal, field: str, rows: list[sqlite3.Row], function: Function
    ) -> bool:
        contributors: set[Person] = set()
        for row in rows:
            if row["tenant_id"] != principal.tenant_id or row["sensitivity"] != "normal":
                return False
            if not (_live(row) and self._readers(row)):  # gone, or its lineage is broken
                return False
            contributors |= _people(row["owner_set"])
        flows = self._flows.get(principal.tenant_id, [])
        return permitted(flows, function, field, len(contributors))

    # Access

    def _may_read(self, principal: Principal, row: sqlite3.Row) -> bool:
        return _live(row) and (principal.tenant_id, principal.id) in self._readers(row)

    def _readers(self, row: sqlite3.Row) -> frozenset[Person]:
        """Everyone ``d`` for whom S(m) ⊆ P(d): those allowed on the item and every ancestor."""
        readers: set[Person] | None = None
        origins: set[Person] = set()
        pending, visited = [row], {row["id"]}
        while pending:
            current = pending.pop()
            sources: list[str] = json.loads(current["derived_from"])
            if current["revoked"] or (current["is_summary"] and not sources):
                return frozenset()
            allowed = _own_readers(current)
            if allowed is not None:
                readers = allowed if readers is None else readers & allowed
            if not current["is_summary"]:
                origins.add((current["tenant_id"], current["owner"]))
            for source in sources:
                if source in visited:
                    continue
                ancestor = self._row(source)
                if ancestor is None:
                    return frozenset()
                visited.add(source)
                pending.append(ancestor)
        # The recorded owners must match the lineage, or one of them was tampered with.
        if origins != _people(row["owner_set"]):
            return frozenset()
        return frozenset(readers or ())

    def _source(self, principal: Principal, item_id: str) -> sqlite3.Row:
        """An item to derive from. Missing and refused items look the same."""
        row = self._row(item_id)
        # Not gone, and with a complete lineage.
        if row and _live(row) and self._readers(row) and self._in_scope(principal, row):
            return row
        raise AccessDenied(f"{principal.id} cannot derive from {item_id}")

    def _in_scope(self, principal: Principal, row: sqlite3.Row) -> bool:
        scope = principal.derive_scope
        whole = scope == "global" or (scope == "tenant" and row["tenant_id"] == principal.tenant_id)
        return whole or self._may_read(principal, row)

    def _owned(self, principal: Principal, item_id: str) -> sqlite3.Row:
        row = self._row(item_id)
        if (
            row is None
            or row["revoked"]
            or (row["tenant_id"], row["owner"]) != (principal.tenant_id, principal.id)
        ):
            raise AccessDenied(f"{principal.id} has no access to {item_id}")
        return row

    # Rows

    def _row(self, item_id: str) -> sqlite3.Row | None:
        row: sqlite3.Row | None = self._db.execute(
            "SELECT * FROM governed_items WHERE id = ?", (item_id,)
        ).fetchone()
        return row

    def _insert(self, item: MemoryItem, sources: list[sqlite3.Row], is_summary: bool) -> None:
        owners = {person for source in sources for person in _people(source["owner_set"])}
        if not is_summary:
            owners.add((item.tenant_id, item.owner))
        with self._db:
            self._db.execute(
                "INSERT INTO governed_items (id, owner, tenant_id, content, own_sensitivity,"
                " sensitivity, shared_with, derived_from, owner_set, is_summary, metadata)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    item.id,
                    item.owner,
                    item.tenant_id,
                    item.content,
                    item.sensitivity,
                    item.sensitivity,
                    json.dumps(item.shared_with),
                    json.dumps(item.derived_from),
                    json.dumps(sorted(owners)),
                    is_summary,
                    json.dumps(item.metadata),
                ),
            )
            self._relabel(item.id)

    def _relabel(self, item_id: str) -> None:
        """Take the item's own label, or else the first label of a source that is not normal."""
        row = self._row(item_id)
        assert row is not None
        sources = [self._row(source) for source in json.loads(row["derived_from"])]
        labels = [row["own_sensitivity"], *(s["sensitivity"] for s in sources if s)]
        label = next((label for label in labels if label != "normal"), "normal")
        self._db.execute("UPDATE governed_items SET sensitivity = ? WHERE id = ?", (label, item_id))

    def _versions(self, item_id: str) -> list[str]:
        """An item and everything whose place it took."""
        rows = self._db.execute(
            """
            WITH RECURSIVE earlier(id) AS (
                VALUES (?)
                UNION
                SELECT old.id FROM governed_items AS old
                JOIN earlier ON old.replaced_by = earlier.id
            )
            SELECT id FROM earlier
            """,
            (item_id,),
        )
        return [row["id"] for row in rows]

    def _descendants(self, item_ids: list[str]) -> list[str]:
        """The items and all that is derived from them, sources before what was made from them."""
        rows = self._db.execute(
            """
            WITH RECURSIVE below(id) AS (
                SELECT value FROM json_each(?)
                UNION
                SELECT child.id
                FROM governed_items AS child, json_each(child.derived_from) AS source
                JOIN below ON below.id = source.value
            )
            SELECT id FROM governed_items WHERE id IN below ORDER BY seq
            """,
            (json.dumps(item_ids),),
        )
        return [row["id"] for row in rows]


def _own_readers(row: sqlite3.Row) -> set[Person] | None:
    """Who the item itself admits, or None if it leaves that to its sources."""
    creator = {(row["tenant_id"], row["owner"])}
    if row["own_sensitivity"] != "normal":
        return creator
    if row["is_summary"]:
        return None
    return creator | {(row["tenant_id"], name) for name in json.loads(row["shared_with"])}


def _live(row: sqlite3.Row) -> bool:
    return not row["revoked"] and row["replaced_by"] is None


def _people(text: str) -> set[Person]:
    return {(tenant_id, name) for tenant_id, name in json.loads(text)}


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.casefold()))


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
