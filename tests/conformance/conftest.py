"""Adapters under conformance test. To test a new adapter, add a factory to ``FACTORIES``."""

import os
from collections.abc import Callable, Collection, Iterator
from typing import Any

import pytest
from fixtures.mapping import stdio_config

from memcanary.adapters import create_adapter
from memcanary.adapters.base import Fault, MemoryAdapter

Make = Callable[..., MemoryAdapter]

PGVECTOR = {"dsn": "${MEMCANARY_TEST_PGVECTOR_DSN}"}
PGVECTOR_RLS = {**PGVECTOR, "rls_role": "memcanary_reader"}


def letta_config() -> dict[str, Any]:
    return {"base_url": os.environ["MEMCANARY_TEST_LETTA_URL"]}


FACTORIES: dict[str, Callable[[Collection[Fault]], MemoryAdapter]] = {
    "fake": lambda faults: create_adapter("fake", faults),
    "sqlite": lambda faults: create_adapter("sqlite", faults),
    "vector": lambda faults: create_adapter("vector", faults),
    "mcp": lambda faults: create_adapter("mcp", faults, stdio_config()),
    "governed": lambda faults: create_adapter("governed", faults),
    "chroma": lambda faults: create_adapter("chroma", faults),
    "qdrant": lambda faults: create_adapter("qdrant", faults),
    "pgvector": lambda faults: create_adapter("pgvector", faults, PGVECTOR),
    "pgvector-rls": lambda faults: create_adapter("pgvector", faults, PGVECTOR_RLS),
    "llamaindex": lambda faults: create_adapter("llamaindex", faults),
    "letta": lambda faults: create_adapter("letta", faults, letta_config()),
    "cognee": lambda faults: create_adapter("cognee", faults),
    "langgraph": lambda faults: create_adapter("langgraph", faults),
    "mem0": lambda faults: create_adapter("mem0", faults),
    "zep": lambda faults: create_adapter("zep", faults),
}
# Adapters for systems that we do not make leak. The baselines prove that the scenarios can fail.
STRICT_ONLY = {"governed", "zep", "letta", "cognee"}
MARKS: dict[str, Any] = {
    "mcp": pytest.mark.mcp,
    "chroma": pytest.mark.extra("chromadb"),
    "qdrant": pytest.mark.extra("qdrant_client"),
    "llamaindex": pytest.mark.extra("llama_index"),
    "letta": pytest.mark.letta,
    "pgvector": pytest.mark.pgvector,
    "pgvector-rls": pytest.mark.pgvector,
    **{name: pytest.mark.vendor(name) for name in ("langgraph", "mem0", "zep", "cognee")},
}


@pytest.fixture
def strict_only(request: pytest.FixtureRequest) -> bool:
    return request.node.callspec.params["make"] in STRICT_ONLY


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
