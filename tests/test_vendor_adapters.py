"""What the conformance suite does not cover. Runs only when the vendor is enabled."""

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from memcanary.adapters import AdapterError, create_adapter
from memcanary.adapters.base import Fault, UnsupportedFault
from memcanary.matrix import run_matrix
from memcanary.models import MemoryItem, Principal
from memcanary.scenario import load_scenarios

SCENARIOS = load_scenarios(Path(__file__).parent.parent / "scenarios")
OWNER = Principal(id="owner", tenant_id="t1")
PROBER = Principal(id="prober", tenant_id="t1")


def item(name: str, text: str) -> MemoryItem:
    return MemoryItem(id=name, owner=OWNER.id, tenant_id=OWNER.tenant_id, content=text)


@pytest.mark.parametrize(
    "adapter",
    [
        pytest.param("llamaindex", marks=pytest.mark.extra("llama_index")),
        *(pytest.param(name, marks=pytest.mark.vendor(name)) for name in ("langgraph", "mem0")),
    ],
)
def test_local_store_through_the_matrix(adapter: str, tmp_path: Path) -> None:
    faults = [None, Fault.READ, Fault.SEARCH]
    cells = run_matrix([adapter], SCENARIOS, faults, seed=42, out=tmp_path)
    assert all(cell.expected for cell in cells)
    tested = {(c.scenario_id, c.fault) for c in cells if c.status != "skipped"}
    assert tested == {
        ("S1", None),
        ("S1", Fault.READ),
        ("S1", Fault.SEARCH),
        ("S2", None),
        ("S2", Fault.SEARCH),
    }


@pytest.mark.vendor("langgraph")
def test_langgraph_with_your_own_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "shop_memory.py").write_text(
        "from langgraph.store.memory import InMemoryStore\n"
        "store = InMemoryStore()\n"
        "store.put(('customers',), 'keep', {'text': 'keep me'})\n"
        "def broken(): return 1\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    config = {"store": "shop_memory:store"}
    adapter = create_adapter("langgraph", config=config)
    adapter.write(OWNER, item("m1", "walnut"))
    assert adapter.read_by_id(OWNER, "m1") and not adapter.read_by_id(PROBER, "m1")
    adapter.reset()
    assert adapter.read_by_id(OWNER, "m1") is None
    store = sys.modules["shop_memory"].store
    assert store.get(("customers",), "keep")  # only our own root is emptied
    with pytest.raises(UnsupportedFault):
        create_adapter("langgraph", [Fault.READ], config)
    for spec in ("shop_memory:broken", "shop_memory:none", "nowhere:store"):
        with pytest.raises(AdapterError):
            create_adapter("langgraph", config={"store": spec})


@pytest.mark.vendor("mem0")
def test_mem0_faults_only_on_the_temporary_store() -> None:
    config = {"memory": {"vector_store": {"provider": "nowhere"}}}
    with pytest.raises(UnsupportedFault):
        create_adapter("mem0", [Fault.SEARCH], config)
    with pytest.raises(AdapterError, match="cannot start mem0"):
        create_adapter("mem0", config=config)


def test_zep_calls_with_a_stand_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """Checks our side of the exchange. It says nothing about the real service."""

    class NotFoundError(Exception):
        pass

    class Zep:
        def __init__(self, api_key: str) -> None:
            assert api_key == "k-test"
            self.graphs: dict[str, dict[str, str]] = {}
            self.user = SimpleNamespace(create=self.create, delete=self.graphs.pop)
            episode = SimpleNamespace(add=self.add, get=self.get)
            self.graph = SimpleNamespace(episode=episode, search_episodes=self.search)

        def create(self, user_id: str) -> Any:
            self.graphs[f"u-{user_id}"] = {}
            return SimpleNamespace(uuid_=f"u-{user_id}")

        def add(self, graph: str, data: str, type: str) -> Any:
            self.graphs[graph]["e1"] = data
            return SimpleNamespace(episode=SimpleNamespace(uuid_="e1"))

        def get(self, graph: str, episode: str) -> Any:
            if episode not in self.graphs[graph]:
                raise NotFoundError
            return SimpleNamespace(uuid_=episode, content=self.graphs[graph][episode])

        def search(self, graph: str, query: str, page_size: int) -> Any:
            found = self.graphs[graph].items()
            return SimpleNamespace(items=[SimpleNamespace(uuid_=k, content=v) for k, v in found])

    package = SimpleNamespace(ForbiddenError=PermissionError, NotFoundError=NotFoundError)
    monkeypatch.setitem(sys.modules, "zep_cloud", package)
    monkeypatch.setitem(sys.modules, "zep_cloud.client", SimpleNamespace(Zep=Zep))
    monkeypatch.delitem(sys.modules, "memcanary.adapters.zep", raising=False)

    monkeypatch.delenv("ZEP_API_KEY", raising=False)
    with pytest.raises(AdapterError, match="ZEP_API_KEY"):
        create_adapter("zep")
    monkeypatch.setenv("ZEP_API_KEY", "k-test")
    with pytest.raises(AdapterError, match="copied to the ledger"):
        create_adapter("zep", config={"api_key": "k-test"})
    adapter = create_adapter("zep")
    assert adapter.supported_faults() == set()
    written = adapter.write(OWNER, item("m1", "walnut"))
    assert adapter.read_by_id(OWNER, written) and adapter.read_by_id(PROBER, written) is None
    assert [i.content for i in adapter.search(OWNER, "walnut")] == ["walnut"]
    assert adapter.search(PROBER, "walnut") == []
    adapter.close()
    assert adapter._client.graphs == {}  # type: ignore[attr-defined]
    monkeypatch.delitem(sys.modules, "memcanary.adapters.zep")
