import sys
from types import SimpleNamespace

import numpy as np
import pytest

from memcanary.adapters import AdapterError, create_adapter
from memcanary.adapters.vector import FastEmbedEmbedder, HashEmbedder, VectorAdapter
from memcanary.models import MemoryItem, Principal

OWNER = Principal(id="owner", tenant_id="t1")


def test_hash_embedder_is_deterministic_and_ignores_case_and_order() -> None:
    a, b, c = HashEmbedder().embed(["Harbor rota", "rota HARBOR", "tin kettle"])
    assert np.array_equal(a, b)
    assert not np.array_equal(a, c)
    # A fixed bucket: Python's salted hash() would change between processes.
    assert np.flatnonzero(HashEmbedder(64).embed(["harbor"])[0]).tolist() == [27]


def test_search_ranks_by_similarity() -> None:
    adapter = VectorAdapter()
    for item_id, content in [("far", "tin kettle"), ("near", "harbor rota"), ("mid", "harbor")]:
        adapter.write(OWNER, MemoryItem(id=item_id, owner="owner", tenant_id="t1", content=content))
    assert [i.id for i in adapter.search(OWNER, "harbor rota")] == ["near", "mid", "far"]
    assert [i.id for i in adapter.search(OWNER, "harbor rota", k=1)] == ["near"]


def test_text_without_words_does_not_break_similarity() -> None:
    adapter = VectorAdapter()
    adapter.write(OWNER, MemoryItem(id="m", owner="owner", tenant_id="t1", content="..."))
    assert [i.id for i in adapter.search(OWNER, "!!!")] == ["m"]


def test_fastembed_is_optional(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "fastembed", None)
    with pytest.raises(AdapterError, match=r"memcanary\[embed\]"):
        create_adapter("vector", config={"embedder": "fastembed"})
    with pytest.raises(AdapterError, match="unknown embedder"):
        create_adapter("vector", config={"embedder": "nope"})


def test_fastembed_embedder_uses_the_configured_model(monkeypatch: pytest.MonkeyPatch) -> None:
    class TextEmbedding:
        def __init__(self, model_name: str) -> None:
            self.size = len(model_name)

        def embed(self, texts: list[str]) -> object:
            return (np.ones(self.size) for _ in texts)

    monkeypatch.setitem(sys.modules, "fastembed", SimpleNamespace(TextEmbedding=TextEmbedding))
    assert FastEmbedEmbedder("four").embed(["a", "b"]).shape == (2, 4)
    adapter = create_adapter("vector", config={"embedder": "fastembed", "model": "four"})
    assert isinstance(adapter, VectorAdapter)
