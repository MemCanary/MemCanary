"""Adapters connecting MemCanary to memory systems, and the registry that names them."""

from collections.abc import Callable, Collection

from memcanary.adapters.base import Fault, MemoryAdapter
from memcanary.adapters.fake import FakeAdapter


class AdapterError(Exception):
    """The requested adapter does not exist."""


ADAPTERS: dict[str, Callable[..., MemoryAdapter]] = {"fake": FakeAdapter}


def create_adapter(name: str, faults: Collection[Fault] = ()) -> MemoryAdapter:
    """Create the adapter registered as ``name``, leaking on the given paths."""
    if name not in ADAPTERS:
        raise AdapterError(f"unknown adapter {name!r}; available: {', '.join(sorted(ADAPTERS))}")
    return ADAPTERS[name](faults=faults)
