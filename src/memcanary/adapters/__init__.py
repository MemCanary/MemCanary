"""Adapters connecting MemCanary to memory systems, and the registry that names them."""

import inspect
from collections.abc import Collection, Mapping
from importlib import import_module
from typing import Any

from memcanary.adapters.base import AdapterError, Fault, MemoryAdapter

__all__ = ["ADAPTERS", "AdapterError", "create_adapter"]

# Imported on demand, so that an adapter's dependencies are needed only when it is used.
ADAPTERS = {
    "fake": "memcanary.adapters.fake:FakeAdapter",
    "sqlite": "memcanary.adapters.sqlite:SqliteAdapter",
    "vector": "memcanary.adapters.vector:VectorAdapter",
    "governed": "memcanary.adapters.governed:GovernedAdapter",
    "mcp": "memcanary.adapters.mcp:McpAdapter",
}


def create_adapter(
    name: str, faults: Collection[Fault] = (), config: Mapping[str, Any] | None = None
) -> MemoryAdapter:
    """Create the adapter registered as ``name``, leaking on the given paths.

    ``config`` holds the adapter's own constructor arguments.
    """
    if name not in ADAPTERS:
        raise AdapterError(f"unknown adapter {name!r}; available: {', '.join(sorted(ADAPTERS))}")
    if config and "faults" in config:
        raise AdapterError("faults are chosen per run, not in an adapter's config")
    module, _, attribute = ADAPTERS[name].partition(":")
    adapter_class = getattr(import_module(module), attribute)
    arguments = {"faults": faults, **(config or {})}
    try:
        inspect.signature(adapter_class).bind(**arguments)
    except TypeError as error:
        raise AdapterError(f"bad config for adapter {name!r}: {error}") from error
    adapter: MemoryAdapter = adapter_class(**arguments)
    return adapter
