"""Adapters under conformance test. To test a new adapter, add a factory to ``FACTORIES``."""

from collections.abc import Callable, Collection, Iterator
from typing import Any

import pytest
from fixtures.mapping import stdio_config

from memcanary.adapters import create_adapter
from memcanary.adapters.base import Fault, MemoryAdapter

Make = Callable[..., MemoryAdapter]

FACTORIES: dict[str, Callable[[Collection[Fault]], MemoryAdapter]] = {
    "fake": lambda faults: create_adapter("fake", faults),
    "sqlite": lambda faults: create_adapter("sqlite", faults),
    "vector": lambda faults: create_adapter("vector", faults),
    "mcp": lambda faults: create_adapter("mcp", faults, stdio_config()),
}
MARKS: dict[str, Any] = {"mcp": pytest.mark.mcp}


@pytest.fixture(params=[pytest.param(name, marks=MARKS.get(name, ())) for name in FACTORIES])
def make(request: pytest.FixtureRequest) -> Iterator[Make]:
    """Create adapters with the given faults, and close them after the test."""
    created: list[MemoryAdapter] = []

    def factory(*faults: Fault) -> MemoryAdapter:
        adapter = FACTORIES[request.param](faults)
        created.append(adapter)
        return adapter

    yield factory
    for adapter in created:
        adapter.close()
