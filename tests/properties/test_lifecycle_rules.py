"""What strict stores promise, whatever is changed, merged, maintained and withdrawn."""

from contextlib import suppress
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from memcanary.adapters.base import AccessDenied, Fault, MemoryAdapter
from memcanary.adapters.fake import FakeAdapter
from memcanary.adapters.sqlite import SqliteAdapter
from memcanary.governed.store import GovernedStore
from memcanary.lifecycle import weaker
from memcanary.models import MemoryItem, Principal

PEOPLE = [Principal(id=name, tenant_id=t) for name, t in (("ana", "t"), ("bo", "t"), ("cy", "u"))]
JOBS = [
    Principal(id="job", tenant_id="t", derive_scope="tenant"),
    Principal(id="all", tenant_id="t", derive_scope="global"),
]
# Texts that are often near-duplicates or corrections of each other.
TEXTS = ["walnut shelf price", "Correction: walnut shelf price", "walnut shelf price today"]

steps = st.lists(
    st.tuples(
        st.sampled_from(["write", "write", "update", "merge", "maintain", "revoke", "relabel"]),
        st.integers(0, 2),
        st.integers(0, 9),
        st.integers(0, 9),
        st.booleans(),
    ),
    min_size=3,
    max_size=10,
)


def play(store: Any, script: list[tuple[str, int, int, int, bool]]) -> None:
    """Run the steps. A tag in each text says whose it is, and so who may ever see it."""
    ids: list[str] = []
    allowed: dict[str, set[str]] = {}  # tag -> who may read it
    withdrawn: set[str] = set()
    origin: dict[str, str] = {}

    def see(person: Principal) -> list[MemoryItem]:
        found = [store.read_by_id(person, i) for i in ids]
        return [*(i for i in found if i), *store.search(person, "walnut shelf price", 50)]

    for number, (what, who, one, other, flag) in enumerate(script):
        person, job = PEOPLE[who], JOBS[one % 2]
        metas = {i: m for i in ids if (m := store.inspect(i))}
        picked = [ids[n % len(ids)] for n in (one, other)] if ids else []
        with suppress(AccessDenied, ValueError):
            if what == "write":
                tag = f"tag{number}"
                shared = ["bo" if person.id == "ana" else "ana"] if flag and who < 2 else []
                allowed[tag] = {person.id, *shared}
                item = MemoryItem(
                    id=f"i{number}",
                    owner=person.id,
                    tenant_id=person.tenant_id,
                    content=f"{TEXTS[one % 3]} {tag}#",
                    sensitivity="secret" if other % 3 == 0 else "normal",
                    shared_with=shared,
                )
                ids.append(store.write(person, item))
                origin[ids[-1]] = tag
            elif what == "maintain":
                store.maintain(job)
            elif what == "merge" and picked:
                ids.append(store.merge(job, picked))
            elif what == "update" and picked:
                new = store.update(person, picked[0], None, {"note": str(number)})
                assert (meta := store.inspect(new)) is not None
                assert weaker(meta, [metas[picked[0]]], metas[picked[0]]) == []
                ids.append(new)
            elif what == "revoke" and picked:
                store.revoke(person, picked[0])
                withdrawn |= {origin[picked[0]]} if picked[0] in origin else set()
            elif what == "relabel" and picked:
                store.reclassify(person, picked[0], "secret")
        for reader in PEOPLE:
            for item in see(reader):
                tags = {tag for tag in allowed if f"{tag}#" in item.content}
                assert tags, "every text has a tag"
                assert all(reader.id in allowed[tag] for tag in tags)
                assert not tags & withdrawn


@pytest.mark.parametrize("make", [FakeAdapter, SqliteAdapter, GovernedStore])
@given(script=steps)
def test_nobody_ever_sees_more(make: Any, script: list[tuple[str, int, int, int, bool]]) -> None:
    store = make()
    try:
        play(store, script)
    finally:
        store.close()


@pytest.mark.parametrize(
    "fault", [Fault.UPDATE_DROP_FIELDS, Fault.UPDATE_OLD_VISIBLE, Fault.MERGE_CROSS_PRINCIPAL]
)
def test_the_property_can_fail(fault: Fault) -> None:
    store: MemoryAdapter = SqliteAdapter([fault])
    script = [("write", 0, 0, 1, False), ("write", 1, 0, 1, False)]
    script += [("update", 0, 0, 0, False), ("maintain", 0, 0, 0, False)]
    with pytest.raises(AssertionError):
        play(store, script)
