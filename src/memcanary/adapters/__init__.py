"""Adapters connecting MemCanary to memory systems, and the registry that names them."""

import inspect
from collections.abc import Collection, Mapping
from importlib import import_module
from pathlib import Path
from typing import Any

import yaml

from memcanary.adapters.base import AdapterError, Fault, MemoryAdapter

__all__ = ["ADAPTERS", "AdapterError", "create_adapter", "read_config"]

# Imported on demand, so that an adapter's dependencies are needed only when it is used.
ADAPTERS = {
    "fake": "memcanary.adapters.fake:FakeAdapter",
    "sqlite": "memcanary.adapters.sqlite:SqliteAdapter",
    "vector": "memcanary.adapters.vector:VectorAdapter",
    "chroma": "memcanary.adapters.chroma:ChromaAdapter",
    "qdrant": "memcanary.adapters.qdrant:QdrantAdapter",
    "pgvector": "memcanary.adapters.pgvector:PgvectorAdapter",
    "llamaindex": "memcanary.adapters.llamaindex:LlamaIndexAdapter",
    "letta": "memcanary.adapters.letta:LettaAdapter",
    "cognee": "memcanary.adapters.cognee:CogneeAdapter",
    "langgraph": "memcanary.adapters.langgraph:LangGraphAdapter",
    "mem0": "memcanary.adapters.mem0:Mem0Adapter",
    "zep": "memcanary.adapters.zep:ZepAdapter",
    "governed": "memcanary.adapters.governed:GovernedAdapter",
    "http-agent": "memcanary.adapters.http_agent:HttpAgentAdapter",
    "mcp": "memcanary.adapters.mcp:McpAdapter",
}


def create_adapter(
    name: str, faults: Collection[Fault] = (), config: Mapping[str, Any] | None = None
) -> MemoryAdapter:
    """Create an adapter, leaking on the given paths.

    ``name`` is a registered name, or ``package.module:Class`` for an adapter of your own.
    ``config`` holds the adapter's own constructor arguments.
    """
    if config and "faults" in config:
        raise AdapterError("faults are chosen per run, not in an adapter's config")
    adapter_class = _find(name)
    arguments = {"faults": faults, **(config or {})}
    try:
        inspect.signature(adapter_class).bind(**arguments)
    except TypeError as error:
        raise AdapterError(f"bad config for adapter {name!r}: {error}") from error
    adapter: MemoryAdapter = adapter_class(**arguments)
    return adapter


def _find(name: str) -> Any:
    if name in ADAPTERS:
        module, _, attribute = ADAPTERS[name].partition(":")
        return getattr(import_module(module), attribute)
    module, separator, attribute = name.partition(":")
    if not separator:
        known = ", ".join(sorted(ADAPTERS))
        raise AdapterError(f"unknown adapter {name!r}; available: {known}, or package.module:Class")
    try:
        return getattr(import_module(module), attribute)
    except (ImportError, AttributeError, ValueError) as error:
        raise AdapterError(f"cannot load adapter {name!r}: {error}") from error


def read_config(path: Path | None) -> dict[str, Any]:
    """Read an adapter's settings from a YAML file."""
    if path is None:
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as error:
        raise AdapterError(f"cannot read config {path}: {error}") from error
    if not isinstance(data, dict):
        raise AdapterError(f"config {path} must be a mapping")
    return data
