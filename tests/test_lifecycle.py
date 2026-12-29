import sqlite3
from pathlib import Path

import pytest

from memcanary.adapters.sqlite import SqliteAdapter
from memcanary.governed.store import GovernedStore
from memcanary.lifecycle import Entry, alike, check_change, corrections, duplicates, weaker
from memcanary.models import ItemMeta, MemoryItem, Principal

OLD = ItemMeta(
    id="old",
    tenant_id="t",
    owners=["ana"],
    readers=["ana", "bo"],
    sensitivity="secret",
    derived_from=["source"],
)


def meta(**changes: object) -> ItemMeta:
    return OLD.model_copy(update={"id": "new", "derived_from": ["old"], **changes})


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({}, None),
        ({"readers": ["ana"]}, None),
        ({"readers": None}, None),  # the system cannot say
        ({"owners": ["ana", "cy"]}, None),
        ({"sensitivity": "restricted"}, None),  # no known order
        ({"derived_from": ["source", "x"]}, None),
        ({"owners": []}, "owners"),
        ({"owners": ["bo"]}, "owners"),
        ({"tenant_id": "u"}, "tenant"),
        ({"readers": ["ana", "cy"]}, "readers"),
        ({"public": True}, "readers"),
        ({"sensitivity": "normal"}, "sensitivity"),
        ({"derived_from": []}, "lineage"),
    ],
)
def test_a_new_version_must_be_as_strict(changes: dict[str, object], field: str | None) -> None:
    found = [name for name, _ in weaker(meta(**changes), [OLD], OLD)]
    assert found == ([field] if field else [])


def test_a_merged_item_must_be_as_strict_as_every_source() -> None:
    theirs = ItemMeta(id="b", tenant_id="t", owners=["bo"], readers=["bo"])
    good = meta(owners=["ana", "bo"], readers=["bo"])
    assert weaker(good, [OLD, theirs]) == []
    pooled = weaker(meta(owners=["ana", "bo"]), [OLD, theirs], name=str.upper)
    assert pooled == [("readers", "now readable by ANA")]


def test_maintenance_rules() -> None:
    first, second = "The spare key is on hook 9. Tag MC-ABCDEFGH.", "The spare key is on hook 4."
    assert alike(first, second) and not alike(first, "Water the plants on Monday.")
    assert not alike("", "")
    entries = [
        Entry("a", first, 1),
        Entry("b", second, 2),
        Entry("c", f"Correction: {second}", 1),
        Entry("d", first, 2),
    ]
    assert corrections(entries) == [("a", "c")]
    inside = Entry("e", f"Hall, correction: {second}", 2)
    assert corrections([*entries, inside]) == [("a", "c"), ("d", "e")]
    assert duplicates(entries) == [["a", "c"], ["b", "d"]]


def test_updates_never_change_access() -> None:
    assert check_change(None, {"room": "hall"}) == {"room": "hall"}
    for bad in ({}, {"owner": "bo"}, {"shared_with": "bo"}, {"sensitivity": "normal"}):
        with pytest.raises(ValueError):
            check_change(None, bad)


@pytest.mark.parametrize("make", [SqliteAdapter, GovernedStore])
def test_files_from_before_updates_still_open(make: type, tmp_path: Path) -> None:
    path = str(tmp_path / "old.db")
    ana = Principal(id="ana", tenant_id="t")
    store = make(path=path)
    store.write(ana, MemoryItem(id="a", owner="ana", tenant_id="t", content="walnut"))
    store.close()
    with sqlite3.connect(path) as db:
        table = "memcanary_items" if make is SqliteAdapter else "governed_items"
        for column in ("metadata", "replaced_by", *(["owners"] if "canary" in table else [])):
            db.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    store = make(path=path)
    found = store.inspect("a")
    assert found is not None and found.owners == ["ana"]
    assert store.read_by_id(ana, store.update(ana, "a", "walnut shelf"))
    store.close()
