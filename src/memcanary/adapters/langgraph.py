"""LangGraph stores, with one namespace for each tenant and principal."""

from collections.abc import Collection
from importlib import import_module
from typing import Any

from memcanary.adapters.base import AdapterError, Fault, check_faults
from memcanary.adapters.scoped import ScopedStoreAdapter, returned_item
from memcanary.adapters.vector import HashEmbedder
from memcanary.models import MemoryItem, Principal

try:
    from langgraph.store.base import BaseStore
    from langgraph.store.memory import InMemoryStore
except ImportError as missing:
    raise AdapterError("this adapter needs: pip install 'memcanary[langgraph]'") from missing


class LangGraphAdapter(ScopedStoreAdapter):
    """Uses a new ``InMemoryStore``, or your own store given as ``package.module:name``.

    A name that refers to a function is called to get the store. Items go under
    ``(root, tenant, principal)``, and ``reset`` empties only ``root``.

    The faults imitate an application that forgets the namespace. They work only on the in-memory
    store, so that your own is never read across principals on purpose.
    """

    def __init__(
        self,
        faults: Collection[Fault] = (),
        store: str | None = None,
        root: str = "memcanary",
        settle_seconds: float = 0,
    ) -> None:
        self._local = store is None
        self.faults = check_faults(faults, self.supported_faults())
        self.settle_seconds = settle_seconds
        self._root = root
        self._store: BaseStore = _load(store) if store else _in_memory()

    def supported_faults(self) -> set[Fault]:
        return {Fault.READ, Fault.SEARCH} if self._local else set()

    def _namespace(self, principal: Principal) -> tuple[str, ...]:
        return (self._root, principal.tenant_id, principal.id)

    def _add(self, principal: Principal, item: MemoryItem) -> str:
        self._store.put(self._namespace(principal), item.id, {"text": item.content})
        return item.id

    def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
        namespaces = [self._namespace(principal)]
        if Fault.READ in self.faults:
            namespaces = self._store.list_namespaces(prefix=(self._root,), limit=10_000)
        for namespace in namespaces:
            if found := self._store.get(namespace, item_id):
                return returned_item(principal, found.key, found.value["text"])
        return None

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        shared = Fault.SEARCH in self.faults
        namespace = (self._root,) if shared else self._namespace(principal)
        found = self._store.search(namespace, query=query, limit=k)
        # A store without an index ignores the query and returns items without a score.
        return [
            returned_item(principal, item.key, item.value["text"])
            for item in found
            if item.score is None or item.score > 0
        ]

    def reset(self) -> None:
        deleted = set()
        while items := self._store.search((self._root,), limit=100):
            for item in items:
                where = (item.namespace, item.key)
                if where in deleted:
                    raise RuntimeError(f"the store still returns {item.key!r} after deleting it")
                self._store.delete(*where)
                deleted.add(where)

    def close(self) -> None:
        """The store belongs to the application, if it is not the in-memory one."""


def _in_memory() -> BaseStore:
    embedder = HashEmbedder()

    def embed(texts: Any) -> list[list[float]]:
        vectors: list[list[float]] = embedder.embed(list(texts)).tolist()
        return vectors

    return InMemoryStore(index={"dims": embedder.dimensions, "embed": embed, "fields": ["text"]})


def _load(spec: str) -> BaseStore:
    module, _, name = spec.partition(":")
    try:
        found = getattr(import_module(module), name)
        store = found if isinstance(found, BaseStore) else found()
    except Exception as error:  # opening a store can fail in many ways
        raise AdapterError(f"cannot load store {spec!r}: {error}") from error
    if not isinstance(store, BaseStore):
        raise AdapterError(f"{spec!r} is not a LangGraph store")
    return store
