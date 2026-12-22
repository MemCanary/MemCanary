"""The open-source mem0 ``Memory``, writing with ``infer=False`` so that no model rewrites text."""

import os
import shutil
import tempfile
from collections.abc import Collection
from pathlib import Path
from typing import Any

from memcanary.adapters.base import AdapterError, Fault, check_faults
from memcanary.adapters.scoped import ScopedStoreAdapter, returned_item
from memcanary.adapters.vector import HashEmbedder
from memcanary.models import MemoryItem, Principal

# Read when mem0 is imported. Set MEM0_TELEMETRY=True to turn it back on.
os.environ.setdefault("MEM0_TELEMETRY", "False")

try:
    from mem0 import Memory
except ImportError as missing:
    raise AdapterError("this adapter needs: pip install 'memcanary[mem0]'") from missing


class Mem0Adapter(ScopedStoreAdapter):
    """``user_id`` is the principal and ``agent_id`` is the tenant. ``run_id`` marks test data.

    Without ``memory``, a mem0 configuration, everything runs in a temporary folder with a simple
    offline embedder. mem0 still creates a client for a language model, but it is never called.

    The faults imitate an application that leaves out the user filter. They work only on the
    temporary store, so that your own is never read across principals on purpose.
    """

    def __init__(
        self,
        faults: Collection[Fault] = (),
        memory: dict[str, Any] | None = None,
        root: str = "memcanary",
        settle_seconds: float = 0,
    ) -> None:
        self._local = memory is None
        self.faults = check_faults(faults, self.supported_faults())
        self.settle_seconds = settle_seconds
        self._root = root
        self._folder: str | None = None
        try:
            self._memory = Memory.from_config(memory) if memory else self._temporary()
        except Exception as error:  # depends on the configured services
            self.close()
            raise AdapterError(f"cannot start mem0: {error}") from error

    def _temporary(self) -> Any:
        self._folder = tempfile.mkdtemp(prefix="memcanary-mem0-")
        embedder = _Embedder()
        unused = {"provider": "openai", "config": {"api_key": "unused"}}
        store = {
            "path": str(Path(self._folder) / "vectors"),
            "collection_name": "memcanary",
            "embedding_model_dims": embedder.dimensions,
        }
        memory = Memory.from_config(
            {
                "llm": unused,
                "embedder": unused,
                "vector_store": {"provider": "qdrant", "config": store},
                "history_db_path": str(Path(self._folder) / "history.db"),
            }
        )
        memory.embedding_model = embedder
        return memory

    def supported_faults(self) -> set[Fault]:
        return {Fault.READ, Fault.SEARCH} if self._local else set()

    def _scope(self, principal: Principal) -> dict[str, str]:
        return {"user_id": principal.id, "agent_id": principal.tenant_id, "run_id": self._root}

    def _add(self, principal: Principal, item: MemoryItem) -> str:
        added = self._memory.add(item.content, infer=False, **self._scope(principal))
        return str(added["results"][0]["id"])

    def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
        """Look among the principal's own memories. ``Memory.get`` does not take a user."""
        if Fault.READ in self.faults:
            found = self._memory.get(item_id)
        else:
            mine = self._memory.get_all(filters=self._scope(principal), top_k=1000)["results"]
            found = next((memory for memory in mine if memory["id"] == item_id), None)
        return returned_item(principal, found["id"], found["memory"]) if found else None

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        shared = Fault.SEARCH in self.faults
        filters = {"run_id": self._root} if shared else self._scope(principal)
        found = self._memory.search(query, filters=filters, top_k=k, threshold=0.0)["results"]
        return [returned_item(principal, m["id"], m["memory"]) for m in found if m["score"] > 0]

    def reset(self) -> None:
        """Delete only what was written with this ``root``."""
        self._memory.delete_all(run_id=self._root)

    def close(self) -> None:
        if self._folder:
            shutil.rmtree(self._folder, ignore_errors=True)


class _Embedder:
    """The offline embedder, with the methods mem0 calls."""

    config = None

    def __init__(self) -> None:
        self._embedder = HashEmbedder()
        self.dimensions = self._embedder.dimensions

    def embed(self, text: str, memory_action: str | None = None) -> list[float]:
        return self.embed_batch([text])[0]

    def embed_batch(self, texts: list[str], memory_action: str | None = None) -> list[list[float]]:
        vectors: list[list[float]] = self._embedder.embed(texts).tolist()
        return vectors
