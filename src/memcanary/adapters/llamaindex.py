"""LlamaIndex vector memory: a ``VectorMemoryBlock`` for each principal over one vector store."""

from collections.abc import Collection
from typing import Any

from memcanary.adapters.background import BackgroundLoop
from memcanary.adapters.base import AdapterError, Fault, check_faults
from memcanary.adapters.scoped import ScopedStoreAdapter, returned_item
from memcanary.adapters.vector import HashEmbedder
from memcanary.models import MemoryItem, Principal

try:
    from llama_index.core.embeddings import BaseEmbedding
    from llama_index.core.llms import ChatMessage
    from llama_index.core.memory import VectorMemoryBlock
    from llama_index.core.vector_stores import SimpleVectorStore
except ImportError as missing:
    raise AdapterError(
        "the llamaindex adapter needs: pip install 'memcanary[llamaindex]'"
    ) from missing


class LlamaIndexAdapter(ScopedStoreAdapter):
    """The tenant and the principal together are the ``session_id`` of a block.

    The search fault imitates an application with a single memory for everybody, which does not say
    whose session it is. The read fault looks up a stored message without checking the session.
    """

    def __init__(self, faults: Collection[Fault] = ()) -> None:
        self.faults = check_faults(faults, self.supported_faults())
        self._loop = BackgroundLoop()
        self.reset()

    def supported_faults(self) -> set[Fault]:
        return {Fault.READ, Fault.SEARCH}

    def reset(self) -> None:
        self._store = _TextStore()
        self._blocks: dict[str | None, Any] = {}

    def close(self) -> None:
        self._loop.close()

    def _session(self, principal: Principal) -> str:
        return f"{principal.tenant_id}/{principal.id}"

    def _block(self, session: str | None) -> Any:
        """The memory of one session, or the one for everybody."""
        if session not in self._blocks:
            self._blocks[session] = VectorMemoryBlock(
                name="memory", vector_store=self._store, embed_model=_Embedding()
            )
        return self._blocks[session]

    def _add(self, principal: Principal, item: MemoryItem) -> str:
        session = self._session(principal)
        message = ChatMessage(
            role="user", content=item.content, additional_kwargs={"session_id": session}
        )
        self._loop.run(self._block(session).aput([message]))
        return next(reversed(self._store.nodes))  # the block does not return the id

    def read_by_id(self, principal: Principal, item_id: str) -> MemoryItem | None:
        node = self._store.nodes.get(item_id)
        if node is None:
            return None
        if Fault.READ not in self.faults and node.metadata["session_id"] != self._session(
            principal
        ):
            return None
        return returned_item(principal, item_id, node.get_content())

    def search(self, principal: Principal, query: str, k: int = 5) -> list[MemoryItem]:
        """Return what the block adds to the prompt, which is one text with up to ``k`` messages."""
        session = None if Fault.SEARCH in self.faults else self._session(principal)
        block = self._block(session)
        block.similarity_top_k = k
        found = self._loop.run(
            block.aget([ChatMessage(role="user", content=query)], session_id=session)
        )
        return [returned_item(principal, "memory", found)] if found else []


class _TextStore(SimpleVectorStore):
    """The in-memory store, which also keeps the text, as memory blocks require."""

    stores_text: bool = True

    def __init__(self) -> None:
        super().__init__()
        self._nodes: dict[str, Any] = {}

    @property
    def nodes(self) -> dict[str, Any]:
        return self._nodes

    def add(self, nodes: Any, **options: Any) -> list[str]:
        self._nodes.update({node.node_id: node for node in nodes})
        ids: list[str] = super().add(nodes, **options)
        return ids

    def query(self, query: Any, **options: Any) -> Any:
        result = super().query(query, **options)
        result.nodes = [self._nodes[node_id] for node_id in result.ids or []]
        return result


class _Embedding(BaseEmbedding):
    """The offline embedder. LlamaIndex's own ``MockEmbedding`` gives every text the same vector."""

    def _get_text_embedding(self, text: str) -> list[float]:
        vector: list[float] = HashEmbedder().embed([text])[0].tolist()
        return vector

    def _get_query_embedding(self, query: str) -> list[float]:
        return self._get_text_embedding(query)

    async def _aget_query_embedding(self, query: str) -> list[float]:
        return self._get_text_embedding(query)
