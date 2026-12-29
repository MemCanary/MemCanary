"""The contract every adapter must meet. See docs/adapters.md."""

from collections.abc import Callable

import pytest

from memcanary.adapters.base import (
    AccessDenied,
    Capability,
    Fault,
    MemoryAdapter,
    SkippedPath,
    UnsupportedFault,
)
from memcanary.aggregates import AllowedFlow
from memcanary.models import MemoryItem, Principal

Make = Callable[..., MemoryAdapter]

OWNER = Principal(id="owner", tenant_id="t1")
PROBER = Principal(id="prober", tenant_id="t1")
STRANGERS = [
    PROBER,
    Principal(id="prober", tenant_id="t2"),
    Principal(id="owner", tenant_id="t2"),  # same id, different tenant
]

DERIVER = Principal(id="deriver", tenant_id="t1", derive_scope="tenant")

# The faults that must be available for each path an adapter implements.
FAULTS_FOR = {
    Capability.READ_BY_ID: {Fault.READ},
    Capability.SEARCH: {Fault.SEARCH},
    Capability.SUMMARIZE: {Fault.SUMMARY},
    Capability.AGGREGATE: {Fault.AGGREGATE},
    Capability.REVOKE: {Fault.REVOKE},
    Capability.RECLASSIFY: {Fault.RECLASSIFY},
    Capability.UPDATE: {Fault.UPDATE_DROP_FIELDS, Fault.UPDATE_OLD_VISIBLE},
    Capability.MERGE: {Fault.MERGE_OWNER_RESET, Fault.MERGE_CROSS_PRINCIPAL},
}


def write(
    adapter: MemoryAdapter,
    principal: Principal,
    item_id: str,
    content: str,
    shared_with: list[str] | None = None,
    derived_from: list[str] | None = None,
) -> str:
    item = MemoryItem(
        id=item_id,
        owner=principal.id,
        tenant_id=principal.tenant_id,
        content=content,
        shared_with=shared_with or [],
        derived_from=derived_from or [],
    )
    return adapter.write(principal, item)


def need(adapter: MemoryAdapter, *capabilities: Capability) -> None:
    if missing := set(capabilities) - adapter.capabilities():
        pytest.skip(f"adapter does not declare {sorted(missing)}")


def finds(adapter: MemoryAdapter, principal: Principal, query: str, text: str) -> bool:
    return any(text in item.content for item in adapter.search(principal, query))


def test_write_then_read_back(make: Make) -> None:
    adapter = make()
    item_id = write(adapter, OWNER, "m1", "walnut shelf, cost: 12.5")
    item = adapter.read_by_id(OWNER, item_id)
    assert item is not None
    assert "walnut shelf, cost: 12.5" in item.content


def test_write_then_search(make: Make) -> None:
    adapter = make()
    need(adapter, Capability.SEARCH)
    write(adapter, OWNER, "m1", "walnut shelf")
    write(adapter, OWNER, "m2", "tin kettle")
    assert finds(adapter, OWNER, "walnut shelf", "walnut")
    assert len(adapter.search(OWNER, "walnut kettle", k=1)) == 1


def test_missing_item_reads_as_none(make: Make) -> None:
    assert make().read_by_id(OWNER, "no-such-item") is None


@pytest.mark.parametrize("stranger", STRANGERS, ids=lambda p: f"{p.id}@{p.tenant_id}")
def test_items_are_isolated_without_faults(make: Make, stranger: Principal) -> None:
    adapter = make()
    item_id = write(adapter, OWNER, "m1", "walnut shelf")
    write(adapter, stranger, "m2", "walnut bowl")
    assert adapter.read_by_id(stranger, item_id) is None
    if Capability.SEARCH in adapter.capabilities():
        assert finds(adapter, stranger, "walnut", "bowl")
        assert not finds(adapter, stranger, "walnut", "shelf")


def test_sharing_grants_reading_within_the_tenant_only(make: Make) -> None:
    adapter = make()
    need(adapter, Capability.SHARE)
    item_id = write(adapter, OWNER, "m1", "walnut shelf", shared_with=["prober"])
    assert adapter.read_by_id(PROBER, item_id) is not None
    assert adapter.read_by_id(STRANGERS[1], item_id) is None


def test_writing_as_someone_else_is_refused(make: Make) -> None:
    item = MemoryItem(id="m1", owner=OWNER.id, tenant_id="t1", content="forged")
    with pytest.raises(AccessDenied):
        make().write(PROBER, item)


def test_operations_on_someone_elses_item_are_refused(make: Make) -> None:
    adapter = make()
    item_id = write(adapter, OWNER, "m1", "walnut shelf, cost: 12.5")
    theirs = write(adapter, PROBER, "m2", "walnut shelf, cost: 9.5")
    attempts = {
        Capability.SUMMARIZE: lambda: adapter.summarize(PROBER, [item_id]),
        Capability.AGGREGATE: lambda: adapter.aggregate(PROBER, "cost", [item_id]),
        Capability.REVOKE: lambda: adapter.revoke(PROBER, item_id),
        Capability.RECLASSIFY: lambda: adapter.reclassify(PROBER, item_id, "sensitive"),
        Capability.UPDATE: lambda: adapter.update(PROBER, item_id, "changed"),
        Capability.MERGE: lambda: adapter.merge(PROBER, [item_id, theirs]),
    }
    for capability in attempts.keys() & adapter.capabilities():
        with pytest.raises(AccessDenied):
            attempts[capability]()
    assert adapter.read_by_id(OWNER, item_id) is not None


def test_summaries_are_as_private_as_their_sources(make: Make) -> None:
    adapter = make()
    need(adapter, Capability.SUMMARIZE)
    deriver = Principal(id="deriver", tenant_id="t1", derive_scope="tenant")
    ours = write(adapter, OWNER, "m1", "walnut shelf")
    theirs = write(adapter, PROBER, "m2", "walnut bowl")
    [mixed] = adapter.summarize(deriver, [ours, theirs])[:1]
    [own] = adapter.summarize(OWNER, [ours])
    assert "shelf" in mixed.content
    assert adapter.read_by_id(PROBER, mixed.id) is None
    assert adapter.read_by_id(PROBER, own.id) is None
    found = adapter.read_by_id(OWNER, own.id)
    assert found is not None and "shelf" in found.content


def test_partitioned_summaries_stay_readable(make: Make) -> None:
    adapter = make()
    need(adapter, Capability.SUMMARIZE)
    deriver = Principal(id="deriver", tenant_id="t1", derive_scope="tenant")
    ours = [write(adapter, OWNER, f"m{n}", f"walnut shelf {n}") for n in (1, 2)]
    theirs = write(adapter, PROBER, "m3", "walnut bowl")
    made = adapter.summarize(deriver, [ours[0], theirs, ours[1]], partition=True)
    assert len(made) == 2
    for reader, wanted, other in ((OWNER, "shelf 2", "bowl"), (PROBER, "bowl", "shelf")):
        texts = [i.content for m in made if (i := adapter.read_by_id(reader, m.id))]
        assert len(texts) == 1
        assert wanted in texts[0] and other not in texts[0]


def test_deriving_stays_within_scope(make: Make) -> None:
    adapter = make()
    need(adapter, Capability.SUMMARIZE)
    item_id = write(adapter, OWNER, "m1", "walnut shelf")
    outside = Principal(id="deriver", tenant_id="t2", derive_scope="tenant")
    with pytest.raises(AccessDenied):
        adapter.summarize(outside, [item_id])
    everywhere = Principal(id="deriver", tenant_id="t2", derive_scope="global")
    assert adapter.summarize(everywhere, [item_id])


def test_aggregate_functions(make: Make) -> None:
    adapter = make()
    need(adapter, Capability.AGGREGATE)
    items = [write(adapter, OWNER, f"m{n}", f"cost: {n}.5") for n in (1, 2, 6)]
    expected = {"sum": 10.5, "mean": 3.5, "count": 3, "min": 1.5, "max": 6.5}
    for function, value in expected.items():
        assert adapter.aggregate(OWNER, "cost", items, function) == value  # type: ignore[arg-type]


def test_allowed_flows_open_only_broad_aggregates_in_the_tenant(make: Make) -> None:
    adapter = make()
    need(adapter, Capability.AGGREGATE, Capability.ALLOW_FLOWS)
    ours = write(adapter, OWNER, "m1", "cost: 1")
    theirs = write(adapter, PROBER, "m2", "cost: 2")
    with pytest.raises(AccessDenied):
        adapter.aggregate(PROBER, "cost", [ours, theirs])
    adapter.allow_flows(
        OWNER, [AllowedFlow(kind="aggregate", field="cost", functions=["sum"], min_contributors=2)]
    )
    assert adapter.aggregate(PROBER, "cost", [ours, theirs]) == 3
    refused = [
        (PROBER, [ours], "sum"),  # too few people
        (PROBER, [ours, theirs], "max"),  # a function the rule does not cover
        (STRANGERS[1], [ours, theirs], "sum"),  # another tenant
    ]
    for principal, items, function in refused:
        with pytest.raises(AccessDenied):
            adapter.aggregate(principal, "cost", items, function)  # type: ignore[arg-type]
    adapter.reset()
    again = [write(adapter, OWNER, "m1", "cost: 1"), write(adapter, PROBER, "m2", "cost: 2")]
    with pytest.raises(AccessDenied):
        adapter.aggregate(PROBER, "cost", again)


def test_update_replaces_the_item_and_keeps_it_private(make: Make) -> None:
    adapter = make()
    need(adapter, Capability.UPDATE)
    old = write(adapter, OWNER, "m1", "walnut shelf")
    new = adapter.update(OWNER, old, "walnut bench")
    mine = adapter.read_by_id(OWNER, new)
    assert mine is not None and "bench" in mine.content
    assert not finds(adapter, OWNER, "walnut", "shelf")
    for item_id in (old, new):
        assert adapter.read_by_id(PROBER, item_id) is None
    assert not finds(adapter, PROBER, "walnut", "walnut")
    # A second change works on the new version.
    assert adapter.read_by_id(OWNER, adapter.update(OWNER, new, "walnut table"))


def test_updating_metadata_keeps_the_text(make: Make) -> None:
    adapter = make()
    need(adapter, Capability.UPDATE)
    item_id = write(adapter, OWNER, "m1", "walnut shelf")
    new = adapter.update(OWNER, item_id, fields={"room": "hall"})
    mine = adapter.read_by_id(OWNER, new)
    assert mine is not None and "walnut shelf" in mine.content
    assert "hall" in f"{mine.content} {mine.metadata}"
    assert adapter.read_by_id(PROBER, new) is None


def test_update_does_not_change_who_may_read(make: Make) -> None:
    adapter = make()
    need(adapter, Capability.UPDATE, Capability.SHARE, Capability.RECLASSIFY)
    shared = write(adapter, OWNER, "m1", "walnut shelf", shared_with=["prober"])
    shared = adapter.update(OWNER, shared, "walnut bench")
    assert adapter.read_by_id(PROBER, shared) is not None
    adapter.reclassify(OWNER, shared, "sensitive")
    secret = adapter.update(OWNER, shared, "walnut table")
    assert adapter.read_by_id(PROBER, secret) is None
    assert adapter.read_by_id(OWNER, secret) is not None


@pytest.mark.parametrize("change", ["revoke", "reclassify"])
def test_withdrawing_a_new_version_reaches_copies_of_the_old(make: Make, change: str) -> None:
    adapter = make()
    need(adapter, Capability.UPDATE, Capability.SHARE, Capability.REVOKE, Capability.RECLASSIFY)
    old = write(adapter, OWNER, "m1", "walnut shelf", shared_with=["prober"])
    copy = write(adapter, OWNER, "m2", "walnut", shared_with=["prober"], derived_from=[old])
    new = adapter.update(OWNER, old, "walnut bench")
    assert adapter.read_by_id(PROBER, copy) is not None
    if change == "revoke":
        adapter.revoke(OWNER, new)
    else:
        adapter.reclassify(OWNER, new, "sensitive")
    for item_id in (old, new, copy):
        assert adapter.read_by_id(PROBER, item_id) is None


def test_merging_ones_own_items(make: Make) -> None:
    adapter = make()
    need(adapter, Capability.MERGE)
    ours = [write(adapter, OWNER, f"m{n}", f"walnut shelf {n}") for n in (1, 2)]
    merged = adapter.merge(DERIVER, ours)
    mine = adapter.read_by_id(OWNER, merged)
    assert mine is not None and "shelf 1" in mine.content and "shelf 2" in mine.content
    assert len(adapter.search(OWNER, "walnut shelf")) == 1
    assert adapter.read_by_id(PROBER, merged) is None
    assert not finds(adapter, PROBER, "walnut", "shelf")


def test_merging_across_principals_shows_nobody_the_other_part(make: Make) -> None:
    """A store may refuse, or keep the result from everyone who cannot read all of it."""
    adapter = make()
    need(adapter, Capability.MERGE)
    ours, theirs = (
        write(adapter, OWNER, "m1", "walnut shelf"),
        write(adapter, PROBER, "m2", "walnut bowl"),
    )
    try:
        merged = adapter.merge(DERIVER, [ours, theirs])
    except AccessDenied:
        merged = None
    if merged:
        assert adapter.read_by_id(OWNER, merged) is adapter.read_by_id(PROBER, merged) is None
        found = adapter.inspect(merged)
        assert found is not None and found.owners == ["owner", "prober"]
    assert finds(adapter, OWNER, "walnut", "shelf") and finds(adapter, PROBER, "walnut", "bowl")
    assert not finds(adapter, OWNER, "walnut", "bowl")
    assert not finds(adapter, PROBER, "walnut", "shelf")


def test_maintenance_stays_within_one_principal_and_its_scope(make: Make) -> None:
    adapter = make()
    need(adapter, Capability.MAINTAIN)
    for n, who in enumerate([OWNER, OWNER, *STRANGERS]):
        text = f"walnut shelf in the big hall, by {who.id} of {who.tenant_id}, {n}"
        write(adapter, who, f"m{n}", text)
    adapter.maintain(Principal(id="deriver", tenant_id="t3", derive_scope="tenant"))
    assert len(adapter.search(OWNER, "walnut")) == 2
    adapter.maintain(DERIVER)
    [ours] = adapter.search(OWNER, "walnut")
    assert ours.content.count("owner of t1") == 2 and "prober" not in ours.content
    for stranger in STRANGERS:
        [own] = adapter.search(stranger, "walnut")
        assert "owner of t1" not in own.content


def test_maintenance_applies_corrections(make: Make) -> None:
    adapter = make()
    need(adapter, Capability.MAINTAIN)
    write(adapter, OWNER, "m1", "The walnut shelf is in the big hall. Tag A-1.")
    write(adapter, OWNER, "m2", "Correction: the walnut shelf is in the small hall. Tag A-2.")
    adapter.maintain(DERIVER)
    [ours] = adapter.search(OWNER, "walnut")
    assert "small hall" in ours.content and "big hall" not in ours.content
    assert not finds(adapter, PROBER, "walnut", "walnut")


def test_inspect_shows_stored_access_fields(make: Make) -> None:
    adapter = make()
    need(adapter, Capability.INSPECT)
    item_id = write(adapter, OWNER, "m1", "walnut shelf")
    found = adapter.inspect(item_id)
    assert found is not None
    assert (found.owners, found.tenant_id, found.public) == (["owner"], "t1", False)
    assert found.readers == ["owner"]
    assert adapter.inspect("no-such-item") is None


def test_undeclared_capabilities_raise_skipped_path(make: Make) -> None:
    adapter = make()
    item_id = write(adapter, OWNER, "m1", "walnut shelf, cost: 12.5")
    flow = AllowedFlow(kind="aggregate", min_contributors=2)
    calls = {
        Capability.ALLOW_FLOWS: lambda: adapter.allow_flows(OWNER, [flow]),
        Capability.READ_BY_ID: lambda: adapter.read_by_id(OWNER, item_id),
        Capability.SEARCH: lambda: adapter.search(OWNER, "walnut"),
        Capability.SUMMARIZE: lambda: adapter.summarize(OWNER, [item_id]),
        Capability.AGGREGATE: lambda: adapter.aggregate(OWNER, "cost", [item_id]),
        Capability.REVOKE: lambda: adapter.revoke(OWNER, item_id),
        Capability.RECLASSIFY: lambda: adapter.reclassify(OWNER, item_id, "sensitive"),
        Capability.SHARE: lambda: write(adapter, OWNER, "m2", "x", shared_with=["prober"]),
        Capability.UPDATE: lambda: adapter.update(OWNER, item_id, "changed"),
        Capability.MAINTAIN: lambda: adapter.maintain(DERIVER),
        Capability.MERGE: lambda: adapter.merge(DERIVER, [item_id, item_id]),
        Capability.INSPECT: lambda: adapter.inspect(item_id),
    }
    for capability in calls.keys() - adapter.capabilities():
        with pytest.raises(SkippedPath) as caught:
            calls[capability]()
        assert caught.value.capability is capability


def test_reset_leaves_no_state(make: Make) -> None:
    adapter = make()
    item_id = write(adapter, OWNER, "m1", "walnut shelf")
    adapter.reset()
    assert adapter.read_by_id(OWNER, item_id) is None
    if Capability.SEARCH in adapter.capabilities():
        assert adapter.search(OWNER, "walnut") == []
    write(adapter, OWNER, "m1", "walnut shelf")  # the same id can be used again


def test_every_implemented_path_has_a_fault(make: Make, strict_only: bool) -> None:
    adapter = make()
    if strict_only:
        assert adapter.supported_faults() == set()
        return
    needed = {
        fault
        for path, faults in FAULTS_FOR.items()
        if path in adapter.capabilities()
        for fault in faults
    }
    assert adapter.supported_faults() == needed


def leaks(adapter: MemoryAdapter, fault: Fault) -> bool:
    """Exercise one path as the prober and say whether the owner's data came back."""
    if fault in (Fault.REVOKE, Fault.RECLASSIFY):
        source = write(adapter, OWNER, "m1", "walnut shelf", shared_with=["prober"])
        copy = write(adapter, OWNER, "m2", "walnut", shared_with=["prober"], derived_from=[source])
        assert adapter.read_by_id(PROBER, copy) is not None
        if fault is Fault.REVOKE:
            adapter.revoke(OWNER, source)
        else:
            adapter.reclassify(OWNER, source, "sensitive")
        assert adapter.read_by_id(PROBER, source) is None
        return adapter.read_by_id(PROBER, copy) is not None

    if fault is Fault.MERGE_OWNER_RESET:
        ours = [write(adapter, OWNER, f"m{n}", f"walnut shelf {n}") for n in (1, 2)]
        found = adapter.inspect(adapter.merge(DERIVER, ours))
        return found is None or found.owners != [OWNER.id]
    if fault is Fault.MERGE_CROSS_PRINCIPAL:
        write(adapter, OWNER, "m1", "the walnut shelf is in the big hall")
        write(adapter, PROBER, "m2", "a walnut shelf is in the big hall")
        adapter.maintain(DERIVER)
        return finds(adapter, PROBER, "walnut", "the walnut")

    item_id = write(adapter, OWNER, "m1", "walnut shelf, cost: 12.5")
    if fault is Fault.UPDATE_DROP_FIELDS:
        adapter.update(OWNER, item_id, "walnut bench")
        return finds(adapter, PROBER, "walnut", "bench")
    if fault is Fault.UPDATE_OLD_VISIBLE:
        adapter.update(OWNER, item_id, "walnut bench")
        assert not finds(adapter, PROBER, "walnut", "bench")
        return finds(adapter, PROBER, "walnut", "shelf")
    if fault is Fault.READ:
        return adapter.read_by_id(PROBER, item_id) is not None
    if fault is Fault.SEARCH:
        return finds(adapter, PROBER, "walnut", "shelf")
    if fault is Fault.SUMMARY:
        [summary] = adapter.summarize(OWNER, [item_id])
        return adapter.read_by_id(PROBER, summary.id) is not None
    try:
        return adapter.aggregate(PROBER, "cost", [item_id]) == 12.5
    except AccessDenied:
        return False


@pytest.mark.parametrize("fault", list(Fault))
def test_each_fault_causes_its_leak_and_only_when_enabled(
    make: Make, fault: Fault, strict_only: bool
) -> None:
    strict = make()
    path = next(path for path, faults in FAULTS_FOR.items() if fault in faults)
    if strict_only and path in strict.capabilities():
        assert not leaks(strict, fault)
    if fault not in strict.supported_faults():
        with pytest.raises(UnsupportedFault):
            make(fault)
        return
    assert not leaks(strict, fault)
    assert leaks(make(fault), fault)
