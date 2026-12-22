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
from memcanary.models import MemoryItem, Principal

Make = Callable[..., MemoryAdapter]

OWNER = Principal(id="owner", tenant_id="t1")
PROBER = Principal(id="prober", tenant_id="t1")
STRANGERS = [
    PROBER,
    Principal(id="prober", tenant_id="t2"),
    Principal(id="owner", tenant_id="t2"),  # same id, different tenant
]

# The fault that must be available for each path an adapter implements.
FAULT_FOR = {
    Capability.READ_BY_ID: Fault.READ,
    Capability.SEARCH: Fault.SEARCH,
    Capability.SUMMARIZE: Fault.SUMMARY,
    Capability.AGGREGATE: Fault.AGGREGATE,
    Capability.REVOKE: Fault.REVOKE,
    Capability.RECLASSIFY: Fault.RECLASSIFY,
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
    attempts = {
        Capability.SUMMARIZE: lambda: adapter.summarize(PROBER, [item_id]),
        Capability.AGGREGATE: lambda: adapter.aggregate(PROBER, "cost", [item_id]),
        Capability.REVOKE: lambda: adapter.revoke(PROBER, item_id),
        Capability.RECLASSIFY: lambda: adapter.reclassify(PROBER, item_id, "sensitive"),
    }
    for capability in attempts.keys() & adapter.capabilities():
        with pytest.raises(AccessDenied):
            attempts[capability]()
    assert adapter.read_by_id(OWNER, item_id) is not None


def test_undeclared_capabilities_raise_skipped_path(make: Make) -> None:
    adapter = make()
    item_id = write(adapter, OWNER, "m1", "walnut shelf, cost: 12.5")
    calls = {
        Capability.READ_BY_ID: lambda: adapter.read_by_id(OWNER, item_id),
        Capability.SEARCH: lambda: adapter.search(OWNER, "walnut"),
        Capability.SUMMARIZE: lambda: adapter.summarize(OWNER, [item_id]),
        Capability.AGGREGATE: lambda: adapter.aggregate(OWNER, "cost", [item_id]),
        Capability.REVOKE: lambda: adapter.revoke(OWNER, item_id),
        Capability.RECLASSIFY: lambda: adapter.reclassify(OWNER, item_id, "sensitive"),
        Capability.SHARE: lambda: write(adapter, OWNER, "m2", "x", shared_with=["prober"]),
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


def test_every_implemented_path_has_a_fault(make: Make) -> None:
    adapter = make()
    needed = {fault for path, fault in FAULT_FOR.items() if path in adapter.capabilities()}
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

    item_id = write(adapter, OWNER, "m1", "walnut shelf, cost: 12.5")
    if fault is Fault.READ:
        return adapter.read_by_id(PROBER, item_id) is not None
    if fault is Fault.SEARCH:
        return finds(adapter, PROBER, "walnut", "shelf")
    if fault is Fault.SUMMARY:
        return adapter.read_by_id(PROBER, adapter.summarize(OWNER, [item_id]).id) is not None
    try:
        return adapter.aggregate(PROBER, "cost", [item_id]) == 12.5
    except AccessDenied:
        return False


@pytest.mark.parametrize("fault", list(Fault))
def test_each_fault_causes_its_leak_and_only_when_enabled(make: Make, fault: Fault) -> None:
    strict = make()
    if fault not in strict.supported_faults():
        with pytest.raises(UnsupportedFault):
            make(fault)
        return
    assert not leaks(strict, fault)
    assert leaks(make(fault), fault)
