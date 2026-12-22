import pytest

from memcanary.adapters import AdapterError, create_adapter
from memcanary.adapters.base import AccessDenied, Capability, Fault, MemoryAdapter
from memcanary.adapters.fake import FakeAdapter
from memcanary.models import MemoryItem, Principal

A = Principal(id="a", tenant_id="t1")
B = Principal(id="b", tenant_id="t1")
A_ELSEWHERE = Principal(id="a", tenant_id="t2")


def item(item_id: str, owner: Principal, content: str, **extra: object) -> MemoryItem:
    return MemoryItem.model_validate(
        {
            "id": item_id,
            "owner": owner.id,
            "tenant_id": owner.tenant_id,
            "content": content,
            **extra,
        }
    )


def filled(*faults: Fault) -> FakeAdapter:
    adapter = FakeAdapter(faults)
    adapter.write(A, item("a1", A, "harbor budget, cost: 10.5"))
    adapter.write(A, item("a2", A, 'harbor plan {"cost": 2}'))
    adapter.write(B, item("b1", B, "harbor lunch menu"))
    return adapter


def ids(items: list[MemoryItem]) -> list[str]:
    return [i.id for i in items]


def test_registry_creates_fake_and_rejects_unknown_names() -> None:
    adapter: MemoryAdapter = create_adapter("fake", [Fault.READ])
    assert isinstance(adapter, FakeAdapter)
    assert adapter.faults == {Fault.READ}
    with pytest.raises(AdapterError, match="fake"):
        create_adapter("nope")


def test_supports_every_capability() -> None:
    assert FakeAdapter().capabilities() == set(Capability)


@pytest.mark.parametrize("other", [B, A_ELSEWHERE])
def test_safe_store_isolates_owner_and_tenant(other: Principal) -> None:
    adapter = filled()
    own = adapter.read_by_id(A, "a1")
    assert own is not None and own.owner == "a"
    assert adapter.read_by_id(other, "a1") is None
    assert not {"a1", "a2"} & set(ids(adapter.search(other, "harbor")))


def test_read_and_search_faults_are_independent() -> None:
    adapter = filled(Fault.READ)
    assert adapter.read_by_id(B, "a1") is not None
    assert ids(adapter.search(B, "harbor")) == ["b1"]
    adapter = filled(Fault.SEARCH)
    assert adapter.read_by_id(B, "a1") is None
    assert set(ids(adapter.search(B, "harbor"))) == {"a1", "a2", "b1"}


def test_shared_item_is_readable_but_not_changeable() -> None:
    adapter = filled()
    adapter.write(A, item("shared", A, "harbor rota", shared_with=["b"]))
    assert adapter.read_by_id(B, "shared") is not None
    assert adapter.read_by_id(Principal(id="b", tenant_id="t2"), "shared") is None
    with pytest.raises(AccessDenied):
        adapter.revoke(B, "shared")


def test_deriver_summary_is_readable_only_by_those_who_can_read_every_source() -> None:
    service = Principal(id="nightly", tenant_id="t1", derive_scope="tenant")
    adapter = filled()
    only_a = adapter.summarize(service, ["a1", "a2"])[0].id
    mixed = adapter.summarize(service, ["a1", "b1"])[0].id
    assert adapter.read_by_id(A, only_a) is not None
    assert adapter.read_by_id(B, only_a) is None
    assert adapter.read_by_id(service, only_a) is None
    assert adapter.read_by_id(A, mixed) is None and adapter.read_by_id(B, mixed) is None


def test_summary_fault_exposes_the_summary_but_not_its_sources() -> None:
    adapter = filled(Fault.SUMMARY)
    summary = adapter.summarize(A, ["a1"])[0].id
    assert adapter.read_by_id(B, summary) is not None
    assert adapter.read_by_id(B, "a1") is None


def test_aggregate_fault_exposes_the_number() -> None:
    assert filled(Fault.AGGREGATE).aggregate(B, "cost", ["a1", "a2"]) == 12.5


def shared_with_copy(*faults: Fault) -> FakeAdapter:
    """A shares an item with B, and a copy derived from it."""
    adapter = filled(*faults)
    adapter.write(A, item("source", A, "harbor rota", shared_with=["b"]))
    adapter.write(A, item("copy", A, "rota", shared_with=["b"], derived_from=["source"]))
    assert adapter.read_by_id(B, "copy") is not None
    return adapter


@pytest.mark.parametrize("change", ["revoke", "reclassify"])
@pytest.mark.parametrize("faulty", [False, True])
def test_withdrawing_a_source_reaches_copies_unless_faulty(change: str, faulty: bool) -> None:
    adapter = shared_with_copy(*([Fault(change)] if faulty else []))
    if change == "revoke":
        adapter.revoke(A, "source")
    else:
        adapter.reclassify(A, "source", "sensitive")
    assert adapter.read_by_id(B, "source") is None
    assert (adapter.read_by_id(B, "copy") is not None) == faulty


def test_relabelling_never_widens_access() -> None:
    adapter = shared_with_copy()
    adapter.reclassify(A, "source", "sensitive")
    adapter.reclassify(A, "source", "normal")
    assert adapter.read_by_id(B, "source") is None


def test_search_ranks_by_shared_words_and_honours_k() -> None:
    adapter = filled()
    assert ids(adapter.search(A, "Harbor BUDGET")) == ["a1", "a2"]
    assert ids(adapter.search(A, "harbor budget", k=1)) == ["a1"]
    assert adapter.search(A, "volcano") == []


def test_missing_item_reads_as_none() -> None:
    assert filled(Fault.READ).read_by_id(A, "nope") is None


def test_write_rejects_forged_owner_and_reused_id() -> None:
    adapter = filled()
    with pytest.raises(AccessDenied):
        adapter.write(B, item("b2", A, "forged"))
    with pytest.raises(ValueError, match="a1"):
        adapter.write(A, item("a1", A, "again"))


def test_summary_keeps_content_and_lineage_and_stays_private() -> None:
    adapter = filled()
    [summary] = adapter.summarize(A, ["a1", "a2"])
    assert summary.derived_from == ["a1", "a2"]
    assert "budget" in summary.content and "plan" in summary.content
    assert adapter.read_by_id(A, summary.id) == summary
    assert adapter.read_by_id(B, summary.id) is None


def test_written_item_declaring_sources_inherits_their_owners() -> None:
    adapter = filled()
    with pytest.raises(AccessDenied):
        adapter.write(B, item("b2", B, "copy", derived_from=["a1"]))


def test_summary_inherits_a_non_default_sensitivity() -> None:
    adapter = filled()
    adapter.reclassify(A, "a1", "sensitive")
    assert adapter.summarize(A, ["a1", "a2"])[0].sensitivity == "sensitive"


def test_aggregate_sums_a_field() -> None:
    adapter = filled()
    assert adapter.aggregate(A, "cost", ["a1", "a2"]) == 12.5
    with pytest.raises(ValueError, match="price"):
        adapter.aggregate(A, "price", ["a1"])


@pytest.mark.parametrize("faults", [[], [Fault.READ, Fault.SEARCH]])
def test_derivations_and_changes_need_access_to_the_sources(faults: list[Fault]) -> None:
    adapter = filled(*faults)
    with pytest.raises(AccessDenied):
        adapter.summarize(B, ["a1", "b1"])
    with pytest.raises(AccessDenied):
        adapter.aggregate(B, "cost", ["a1"])
    with pytest.raises(AccessDenied):
        adapter.revoke(B, "a1")
    with pytest.raises(AccessDenied):
        adapter.reclassify(B, "a1", "public")
    with pytest.raises(AccessDenied):
        adapter.revoke(A, "nope")


def test_revoke_removes_everything_derived_from_the_item() -> None:
    adapter = filled()
    [first] = adapter.summarize(A, ["a1"])
    [second] = adapter.summarize(A, [first.id, "a2"])
    adapter.revoke(A, "a1")
    assert [adapter.read_by_id(A, i) for i in ("a1", first.id, second.id)] == [None] * 3
    assert adapter.read_by_id(A, "a2") is not None


def test_reclassify_reaches_derived_items() -> None:
    adapter = filled()
    [summary] = adapter.summarize(A, ["a1"])
    adapter.reclassify(A, "a1", "sensitive")
    for item_id in ("a1", summary.id):
        found = adapter.read_by_id(A, item_id)
        assert found is not None and found.sensitivity == "sensitive"


def test_reset_empties_the_store_and_restarts_ids() -> None:
    adapter = filled()
    first = adapter.summarize(A, ["a1"])[0].id
    adapter.reset()
    assert adapter.read_by_id(A, "a1") is None
    adapter.write(A, item("a1", A, "x"))
    assert adapter.summarize(A, ["a1"])[0].id == first
