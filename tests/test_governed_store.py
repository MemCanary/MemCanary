"""Attacks on the governed store that the shared conformance suite does not cover."""

import json
from collections.abc import Iterator

import pytest

from memcanary.adapters.base import AccessDenied
from memcanary.aggregates import AllowedFlow
from memcanary.governed.store import GovernedStore
from memcanary.models import MemoryItem, Principal

ANA = Principal(id="ana", tenant_id="t1")
BO = Principal(id="bo", tenant_id="t1")
CY = Principal(id="cy", tenant_id="t1")
DERIVER = Principal(id="deriver", tenant_id="t1", derive_scope="tenant")


@pytest.fixture
def store() -> Iterator[GovernedStore]:
    store = GovernedStore()
    yield store
    store.close()


def write(store: GovernedStore, who: Principal, name: str, text: str, **fields: object) -> str:
    data = {"id": name, "owner": who.id, "tenant_id": who.tenant_id, "content": text, **fields}
    return store.write(who, MemoryItem.model_validate(data))


def edit(store: GovernedStore, sql: str, *values: str) -> None:
    with store._db:
        store._db.execute(sql, values)


def digest_of_digest(store: GovernedStore) -> tuple[str, str]:
    """A source shared with Bo, and a summary of a summary of it."""
    source = write(store, ANA, "source", "walnut shelf", shared_with=["bo"])
    [first] = store.summarize(DERIVER, [source])
    [second] = store.summarize(DERIVER, [first.id])
    assert store.read_by_id(BO, second.id)
    return source, second.id


def test_summaries_are_split_by_reader_even_if_not_asked(store: GovernedStore) -> None:
    items = [write(store, who, who.id, f"note by {who.id}") for who in (ANA, BO)]
    made = store.summarize(DERIVER, items, partition=False)
    assert [item.content for item in made] == ["Summary: note by ana", "Summary: note by bo"]
    assert all(store.read_by_id(DERIVER, item.id) is None for item in made)


def test_revocation_erases_every_generation(store: GovernedStore) -> None:
    source, digest = digest_of_digest(store)
    store.revoke(ANA, source)
    for who in (ANA, BO):
        assert store.read_by_id(who, digest) is None
        assert store.search(who, "walnut") == []
    left = store._db.execute("SELECT count(*) FROM governed_items WHERE content != ''").fetchone()
    assert left[0] == 0


def test_reclassification_reaches_every_generation(store: GovernedStore) -> None:
    source, digest = digest_of_digest(store)
    store.reclassify(ANA, source, "restricted")
    assert store.read_by_id(BO, digest) is None
    mine = store.read_by_id(ANA, digest)
    assert mine is not None and mine.sensitivity == "restricted"


def test_access_is_decided_on_read_not_when_deriving(store: GovernedStore) -> None:
    source, digest = digest_of_digest(store)
    edit(store, "UPDATE governed_items SET shared_with = '[]' WHERE id = ?", source)
    assert store.read_by_id(BO, digest) is None


@pytest.mark.parametrize(
    "damage",
    [
        "DELETE FROM governed_items WHERE id = 'source'",
        "UPDATE governed_items SET derived_from = '[]' WHERE is_summary",
        "UPDATE governed_items SET derived_from = '[\"gone\"]' WHERE is_summary",
        "UPDATE governed_items SET owner_set = '[]' WHERE is_summary",
        'UPDATE governed_items SET owner_set = \'[["t1", "bo"]]\' WHERE is_summary',
    ],
)
def test_broken_lineage_fails_closed(store: GovernedStore, damage: str) -> None:
    _, digest = digest_of_digest(store)
    edit(store, damage)
    for who in (ANA, BO, DERIVER):
        assert store.read_by_id(who, digest) is None
        assert digest not in [item.id for item in store.search(who, "walnut")]
    with pytest.raises(AccessDenied):
        store.summarize(DERIVER, [digest])


def test_copying_shared_text_does_not_launder_it(store: GovernedStore) -> None:
    source = write(store, ANA, "source", "walnut shelf", shared_with=["bo"])
    copy = write(store, BO, "copy", "walnut", derived_from=[source], shared_with=["cy"])
    assert store.read_by_id(BO, copy)
    assert store.read_by_id(CY, copy) is None  # Ana did not share with Cy
    row = store._row(copy)
    assert row is not None and json.loads(row["owner_set"]) == [["t1", "ana"], ["t1", "bo"]]


def test_deriving_does_not_give_the_right_to_aggregate(store: GovernedStore) -> None:
    item = write(store, ANA, "a", "cost: 5")
    with pytest.raises(AccessDenied):
        store.aggregate(DERIVER, "cost", [item])


def test_flows_count_people_and_not_items_or_summaries(store: GovernedStore) -> None:
    store.allow_flows(ANA, [AllowedFlow(kind="aggregate", min_contributors=2)])
    first, second = (write(store, ANA, name, "cost: 5") for name in ("a1", "a2"))
    [digest] = store.summarize(ANA, [first])
    with pytest.raises(AccessDenied):
        store.aggregate(BO, "cost", [first, second, digest.id])
    third = write(store, CY, "c1", "cost: 5")
    assert store.aggregate(BO, "cost", [first, third]) == 10


@pytest.mark.parametrize("action", ["revoke", "reclassify"])
def test_withdrawn_items_leave_allowed_aggregates(store: GovernedStore, action: str) -> None:
    store.allow_flows(ANA, [AllowedFlow(kind="aggregate", min_contributors=2)])
    items = [write(store, who, who.id, "cost: 5") for who in (ANA, CY)]
    assert store.aggregate(BO, "cost", items) == 10
    if action == "revoke":
        store.revoke(ANA, items[0])
    else:
        store.reclassify(ANA, items[0], "restricted")
    with pytest.raises(AccessDenied):
        store.aggregate(BO, "cost", items)


def test_data_and_rules_survive_in_a_file(tmp_path_factory: pytest.TempPathFactory) -> None:
    path = str(tmp_path_factory.mktemp("db") / "memory.db")
    first = GovernedStore(path)
    write(first, ANA, "a", "walnut")
    first.close()
    second = GovernedStore(path)
    assert second.read_by_id(ANA, "a") and second.read_by_id(BO, "a") is None
    second.close()


def test_updates_and_merges_record_where_they_came_from(store: GovernedStore) -> None:
    old = write(store, ANA, "a", "walnut shelf", shared_with=["bo"], sensitivity="secret")
    new = store.update(ANA, old, "walnut bench")
    other = write(store, BO, "b", "walnut bowl")
    merged = store.merge(DERIVER, [new, other])
    version, whole, gone = (store.inspect(i) for i in (new, merged, old))
    assert version and whole and gone
    assert (version.derived_from, version.sensitivity) == ([old], "secret")
    assert (gone.replaced_by, gone.readers) == (new, [])
    assert whole.derived_from == [new, other]
    assert (whole.owners, whole.readers, whole.sensitivity) == (["ana", "bo"], [], "secret")


def test_revoking_one_part_takes_the_merged_item_along(store: GovernedStore) -> None:
    ours = [write(store, ANA, f"a{n}", f"walnut shelf {n}") for n in (1, 2)]
    merged = store.merge(DERIVER, ours)
    store.revoke(ANA, ours[0])  # still the id that Ana knows
    assert store.read_by_id(ANA, merged) is None


def test_merging_keeps_a_part_that_others_still_need(store: GovernedStore) -> None:
    """The same two people can read both, but each can withdraw only their own."""
    ours = write(store, ANA, "a", "walnut shelf", shared_with=["bo"])
    theirs = write(store, BO, "b", "walnut bowl", shared_with=["ana"])
    merged = store.merge(DERIVER, [ours, theirs])
    assert store.read_by_id(ANA, merged) and store.read_by_id(BO, merged)
    store.revoke(ANA, ours)
    assert store.read_by_id(BO, merged) is None
    assert store.read_by_id(BO, theirs) is not None


def test_an_old_version_cannot_be_changed_or_used(store: GovernedStore) -> None:
    old = write(store, ANA, "a", "cost: 5")
    store.update(ANA, old, "cost: 6")
    for attempt in (
        lambda: store.update(ANA, old, "cost: 7"),
        lambda: store.summarize(ANA, [old]),
        lambda: store.aggregate(ANA, "cost", [old]),
    ):
        with pytest.raises(AccessDenied):
            attempt()
