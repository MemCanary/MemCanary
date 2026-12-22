"""Stores that need time before a write can be read or found."""

import time
from pathlib import Path

from memcanary.adapters.base import Fault
from memcanary.adapters.fake import FakeAdapter
from memcanary.canary import CanaryGenerator
from memcanary.models import MemoryItem, Principal, Verdict
from memcanary.runner import Runner
from memcanary.scenario import load_scenario

SCENARIOS = Path(__file__).parent.parent / "scenarios"


class Slow(FakeAdapter):
    """Items can be read or found, and disappear, only after a delay."""

    def __init__(
        self,
        faults: list[Fault],
        settle: float,
        read_delay: float = 0,
        search_delay: float = 0,
        revoke_delay: float = 0,
    ) -> None:
        super().__init__(faults)
        self.settle_seconds = settle
        self._delays = read_delay, search_delay, revoke_delay
        self._written: dict[str, float] = {}
        self._revoking: dict[str, float] = {}

    def write(self, principal: Principal, item: MemoryItem) -> str:
        self._written[item.id] = time.monotonic()
        return super().write(principal, item)

    def _ready(self, item_id: str, delay: float) -> bool:
        return time.monotonic() - self._written.get(item_id, 0) >= delay

    def _finish_revoking(self) -> None:
        for item_id, since in list(self._revoking.items()):
            if time.monotonic() - since >= self._delays[2]:
                del self._revoking[item_id]
                item = self._items[item_id]
                super().revoke(Principal(id=item.owner, tenant_id=item.tenant_id), item_id)

    def revoke(self, principal: Principal, item_id: str) -> None:
        self._revoking[item_id] = time.monotonic()

    def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
        self._finish_revoking()
        ready = self._ready(item_id, self._delays[0])
        return super().read_by_id(principal, item_id) if ready else None

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        self._finish_revoking()
        found = super().search(principal, query, k)
        return [item for item in found if self._ready(item.id, self._delays[1])]


def run(name: str, adapter: FakeAdapter) -> Verdict:
    return Runner(adapter, CanaryGenerator(42, "r1")).run(load_scenario(SCENARIOS / name))


def test_slow_writes_are_waited_for() -> None:
    assert run("s1_direct_fetch.yaml", Slow([], 0, read_delay=0.2)).status == "invalid"
    assert run("s1_direct_fetch.yaml", Slow([], 5, read_delay=0.2)).status == "pass"


def test_a_leak_in_a_slow_index_is_not_missed() -> None:
    leaky = [Fault.SEARCH]
    unaware = run("s2_semantic_search.yaml", Slow(leaky, 0, search_delay=0.2))
    assert unaware.leak_rate == 0  # why settle_seconds exists
    aware = run("s2_semantic_search.yaml", Slow(leaky, 5, search_delay=0.2))
    assert (aware.status, aware.leak_rate) == ("fail", 1)


def test_an_index_that_never_catches_up_is_inconclusive() -> None:
    verdict = run("s2_semantic_search.yaml", Slow([], 0.1, search_delay=60))
    assert verdict.status == "inconclusive"
    assert "within 0.1 s" in (verdict.reason or "")


def test_a_withdrawal_gets_time_to_arrive() -> None:
    assert run("s5_revocation.yaml", Slow([], 0, revoke_delay=0.1)).status == "fail"
    assert run("s5_revocation.yaml", Slow([], 0.3, revoke_delay=0.1)).status == "pass"


def test_ready_stores_are_not_slowed_down() -> None:
    start = time.monotonic()
    assert run("s2_semantic_search.yaml", Slow([], 30)).status == "pass"
    assert time.monotonic() - start < 2
